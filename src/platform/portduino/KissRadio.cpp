#include "KissRadio.h"
#if HAS_KISS_RADIO
#include "MeshRadio.h"
#include "RadioTxHook.h"
#include "Router.h"
#include "Throttle.h"
#include "UptimeClock.h"
#include <algorithm>
#include <cstring>

using meshtastic::transport::Ax25UiCodec;
using meshtastic::transport::KissCodec;
using meshtastic::transport::KissParser;

bool KissRadioConfig::valid() const
{
    Ax25UiCodec::Address parsed;
    return makeKissTcpLink(address, tcpPort) && Ax25UiCodec::parseAddress(source.c_str(), parsed) &&
           Ax25UiCodec::parseAddress(destination.c_str(), parsed) && port >= 0 && port <= 15 && bitrate >= 300 &&
           bitrate <= 1000000 && txDelayMs >= 0 && txDelayMs <= 10000 && txTailMs >= 0 && txTailMs <= 10000;
}

KissRadio::KissRadio(std::unique_ptr<KissLink> link, const KissRadioConfig &settings)
    : concurrency::OSThread("KissRadio"), link(std::move(link)), settings(settings)
{
}

KissRadio::~KissRadio()
{
    disconnect();
}

bool KissRadio::init()
{
    if (!link || !settings.valid())
        return false;
    Ax25UiCodec::parseAddress(settings.source.c_str(), source);
    Ax25UiCodec::parseAddress(settings.destination.c_str(), destination);
    return RadioInterface::init();
}

void KissRadio::applyModemConfig()
{
    // KISS delegates channel access to the TNC; these slots only stagger mesh relays.
    slotTimeMsec = 20;
    savedFreq = 0;
    savedChannelNum = 0;
}

bool KissRadio::reconfigure()
{
    applyModemConfig();
    if (!config.lora.tx_enabled)
        disconnect();
    return true;
}

uint32_t KissRadio::getPacketTime(uint32_t length, bool received)
{
    // AX.25 addresses/control/PID, FCS, flags and worst-case HDLC bit stuffing; KISS escaping is not RF airtime.
    const uint64_t bits = (static_cast<uint64_t>(length) + 18) * 8;
    const uint64_t stuffed = bits + (bits + 4) / 5 + 16;
    return static_cast<uint32_t>((stuffed * 1000 + settings.bitrate - 1) / settings.bitrate) + settings.txDelayMs +
           settings.txTailMs;
}

void KissRadio::releaseFrame(meshtastic_MeshPacket *p)
{
    if (p == scheduled) {
        scheduled = nullptr;
        txLength = txOffset = 0;
    }
    RadioTxHooks::packetReleased(this, p);
    packetPool.release(p);
}

void KissRadio::disconnect()
{
    if (link)
        link->close();
    parser.reset();
    while (auto *p = txQueue.dequeue()) {
        txDrop++;
        releaseFrame(p);
    }
    scheduled = nullptr;
    txLength = txOffset = 0;
    lastOpenMs = Time::getMillis();
    attempted = true;
}

bool KissRadio::sleep()
{
    disconnect();
    concurrency::OSThread::disable();
    return true;
}

bool KissRadio::canSleep(bool deepSleep)
{
    return txQueue.empty() && (!busy || Throttle::deadlinePassed(busyUntilMs));
}

meshtastic_QueueStatus KissRadio::getQueueStatus()
{
    meshtastic_QueueStatus status = {};
    status.free = txQueue.getFree();
    status.maxlen = txQueue.getMaxLen();
    return status;
}

ErrorCode KissRadio::send(meshtastic_MeshPacket *p)
{
    if (p->to == NODENUM_BROADCAST_NO_LORA)
        return ERRNO_SHOULD_RELEASE;
    if (disabled || !config.lora.tx_enabled || !link->isOpen()) {
        txDrop++;
        releaseFrame(p);
        return ERRNO_DISABLED;
    }
    if (p->which_payload_variant != meshtastic_MeshPacket_encrypted_tag || p->encrypted.size > MAX_RADIO_PAYLOAD_LEN ||
        !p->from || txQueue.getFree() == 0 || !txQueue.enqueue(p)) {
        txDrop++;
        releaseFrame(p);
        return ERRNO_UNKNOWN;
    }
    return ERRNO_OK;
}

bool KissRadio::findInTxQueue(NodeNum from, PacketId id)
{
    return txQueue.find(from, id);
}

bool KissRadio::remove(NodeNum from, PacketId id, bool normal, bool late, uint8_t hopLimitLt)
{
    auto *p = txQueue.remove(from, id, normal, late, hopLimitLt);
    if (!p)
        return false;
    const bool partial = p == scheduled && txOffset != 0;
    releaseFrame(p);
    if (partial)
        disconnect(); // a cancelled partial frame must never be completed by a later packet
    return true;
}

bool KissRadio::cancelSending(NodeNum from, PacketId id)
{
    return remove(from, id, true, true);
}

bool KissRadio::removePendingTXPacket(NodeNum from, PacketId id, uint32_t hopLimitLt)
{
    return remove(from, id, true, true, static_cast<uint8_t>(hopLimitLt));
}

void KissRadio::clampToLateRebroadcastWindow(NodeNum from, PacketId id)
{
    auto *p = txQueue.remove(from, id, true, false);
    if (!p)
        return;
    if (p == scheduled && txOffset) {
        releaseFrame(p);
        disconnect();
        return;
    }
    if (p == scheduled) {
        scheduled = nullptr;
        txLength = txOffset = 0;
    }
    p->tx_after = Time::timerEndsAtMillis(getTxDelayMsecWeightedWorst(p->rx_snr));
    if (!txQueue.enqueue(p))
        releaseFrame(p);
}

void KissRadio::scheduleTx()
{
    scheduled = txQueue.getFront();
    txLength = txOffset = 0;
    if (!scheduled)
        return;
    const uint32_t now = Time::getMillis();
    const uint32_t delay = scheduled->tx_after
                               ? (Throttle::deadlinePassedAt(now, scheduled->tx_after) ? 0 : scheduled->tx_after - now)
                               : getTxDelayMsecWeighted(scheduled);
    const uint32_t remaining = busy && !Throttle::deadlinePassedAt(now, busyUntilMs) ? busyUntilMs - now : 0;
    dueMs = now + std::max(delay, remaining);
}

void KissRadio::serviceTx()
{
    if (!txOffset && scheduled != txQueue.getFront())
        scheduleTx();
    if (!scheduled || !Throttle::deadlinePassed(dueMs))
        return;
    if (!txLength) {
        if (RadioTxHooks::holdsRadio(scheduled)) {
            txDrop++;
            releaseFrame(txQueue.dequeue());
            return;
        }
        const size_t length = encodeRadioBuffer(scheduled);
        uint8_t ax25[Ax25UiCodec::MAX_FRAME_LENGTH];
        size_t written = 0;
        if (Ax25UiCodec::encode(destination, source, reinterpret_cast<const uint8_t *>(&radioBuffer), length, ax25, sizeof(ax25),
                                written) != Ax25UiCodec::Result::Ok ||
            KissCodec::encode(static_cast<uint8_t>(settings.port), ax25, written, txFrame, sizeof(txFrame), txLength) !=
                KissCodec::Result::Ok) {
            txDrop++;
            releaseFrame(txQueue.dequeue());
            return;
        }
        writeProgressMs = Time::getMillis();
    }
    if (Throttle::hasElapsed(writeProgressMs, 3000)) {
        disconnect();
        return;
    }
    const int count = link->write(txFrame + txOffset, txLength - txOffset);
    if (count < 0) {
        disconnect();
        return;
    }
    if (count > 0) {
        txOffset += static_cast<size_t>(count);
    }
    if (txOffset == txLength) {
        const uint32_t duration = RadioInterface::getPacketTime(scheduled);
        busyUntilMs = Time::getMillis() + duration;
        busy = true;
        if (airTime)
            airTime->logAirtime(TX_LOG, duration);
        txGood++;
        releaseFrame(txQueue.remove(scheduled->from, scheduled->id));
    }
}

void KissRadio::receiveFrame()
{
    Ax25UiCodec::FrameView frame;
    if (parser.port() != settings.port)
        return;
    if (Ax25UiCodec::decode(parser.data(), parser.size(), frame) != Ax25UiCodec::Result::Ok || !frame.command ||
        std::strcmp(frame.destination.callsign, destination.callsign) || frame.destination.ssid != destination.ssid ||
        frame.informationLength < sizeof(PacketHeader) || frame.informationLength > MAX_LORA_PAYLOAD_LEN) {
        rxBad++;
        return;
    }
    PacketHeader header;
    std::memcpy(&header, frame.information, sizeof(header));
    if (!header.from || !router) {
        rxBad++;
        return;
    }
    auto *p = packetPool.allocZeroed();
    if (!p)
        return;
    p->from = header.from;
    p->to = header.to;
    p->id = header.id;
    p->channel = header.channel;
    p->hop_limit = header.flags & PACKET_FLAGS_HOP_LIMIT_MASK;
    p->hop_start = (header.flags & PACKET_FLAGS_HOP_START_MASK) >> PACKET_FLAGS_HOP_START_SHIFT;
    p->want_ack = (header.flags & PACKET_FLAGS_WANT_ACK_MASK) != 0;
    p->via_mqtt = (header.flags & PACKET_FLAGS_VIA_MQTT_MASK) != 0;
    p->next_hop = p->hop_start ? header.next_hop : NO_NEXT_HOP_PREFERENCE;
    p->relay_node = p->hop_start ? header.relay_node : NO_RELAY_NODE;
    p->which_payload_variant = meshtastic_MeshPacket_encrypted_tag;
    p->encrypted.size = frame.informationLength - sizeof(header);
    std::memcpy(p->encrypted.bytes, frame.information + sizeof(header), p->encrypted.size);
    rxGood++;
    if (airTime)
        airTime->logAirtime(RX_LOG, getPacketTime(static_cast<uint32_t>(frame.informationLength), true));
    // The existing LORA tag selects primary-radio routing/ACK semantics; no KISS enum exists yet.
    deliverToReceiver(p);
}

int32_t KissRadio::runOnce()
{
    if (disabled)
        return 10;
    if (!link->isOpen()) {
        if (!link->connecting() && attempted && !Throttle::hasElapsed(lastOpenMs, reconnectMs))
            return 10;
        attempted = true;
        if (!link->open()) {
            if (!link->connecting()) {
                lastOpenMs = Time::getMillis();
                reconnectMs = std::min(reconnectMs * 2, 10000u);
            }
            return 10;
        }
        parser.reset();
        reconnectMs = 250;
        LOG_INFO("KISS connected to %s:%d", settings.address.c_str(), settings.tcpPort);
    }
    uint8_t bytes[512];
    for (unsigned poll = 0; poll < 4; poll++) {
        const int count = link->read(bytes, sizeof(bytes));
        if (count < 0) {
            disconnect();
            return 10;
        }
        if (!count)
            break;
        for (int i = 0; i < count; i++) {
            const auto event = parser.feed(bytes[i]);
            if (event == KissParser::Event::Frame)
                receiveFrame();
            else if (event != KissParser::Event::None)
                rxBad++;
        }
    }
    serviceTx();
    return 10;
}
#endif
