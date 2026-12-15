// KissRadio (src/platform/portduino/KissRadio.cpp) carries the compact radio header and ciphertext
// through AX.25/KISS without changing Router ownership, ACKs or encryption. A fake nonblocking
// link pins partial writes, bounded queues, cancellation and reconnect boundaries. These checks
// guard truncation of maximum packets, forged zero-sender ingress, stale frames replayed after
// reconnect, and freeing the wrong packet when a higher-priority packet arrives during a write.
#include "MeshTypes.h"
#include "TestUtil.h"
#include "platform/portduino/KissRadio.h"
#include <unity.h>

#if HAS_KISS_RADIO
#include "UptimeClock.h"
#include "mesh/MeshRadio.h"
#include "mesh/MeshService.h"
#include "mesh/RadioTxHook.h"
#include "mesh/Router.h"
#include "support/MockMeshService.h"
#include <algorithm>
#include <cstring>
#include <deque>
#include <vector>

using meshtastic::transport::Ax25UiCodec;
using meshtastic::transport::KissCodec;
using meshtastic::transport::KissParser;

class FakeLink : public KissLink
{
  public:
    bool open() override { return connected = available; }
    bool connecting() const override { return false; }
    bool isOpen() const override { return connected; }
    void close() override
    {
        connected = false;
        incoming.clear();
    }
    int read(uint8_t *data, size_t capacity) override
    {
        if (!connected || failRead)
            return -1;
        size_t count = 0;
        while (count < capacity && !incoming.empty()) {
            data[count++] = incoming.front();
            incoming.pop_front();
        }
        return static_cast<int>(count);
    }
    int write(const uint8_t *data, size_t length) override
    {
        if (!connected || failWrite)
            return -1;
        const size_t count = std::min(chunk, length);
        written.insert(written.end(), data, data + count);
        return static_cast<int>(count);
    }
    bool available = true, connected = false, failRead = false, failWrite = false;
    size_t chunk = 4096;
    std::deque<uint8_t> incoming;
    std::vector<uint8_t> written;
};

class TestRadio : public KissRadio
{
  public:
    using KissRadio::KissRadio;
    using KissRadio::runOnce;
};
class CaptureRouter : public Router
{
  public:
    void enqueueReceivedMessage(meshtastic_MeshPacket *p) override
    {
        received.push_back(*p);
        packetPool.release(p);
    }
    std::vector<meshtastic_MeshPacket> received;
};
class ReleaseHook : public RadioTxHook
{
  public:
    void packetReleased(RadioInterface *, const meshtastic_MeshPacket *p) override { ids.push_back(p->id); }
    std::vector<PacketId> ids;
};

static FakeLink *pipeLink;
static TestRadio *radio;
static CaptureRouter *capture;
static MockMeshService *mockService;
static ReleaseHook *hook;
static KissRadioConfig settings;

void setUp()
{
    Time::setTestMillis(100000);
    config = meshtastic_LocalConfig_init_zero;
    config.lora.tx_enabled = true;
    initRegion();
    airTime = new AirTime();
    settings = KissRadioConfig{};
    settings.source = "N0CALL-1";
    settings.tcpPort = 8001;
    service = mockService = new MockMeshService();
    router = capture = new CaptureRouter();
    hook = new ReleaseHook();
    auto owned = std::make_unique<FakeLink>();
    pipeLink = owned.get();
    radio = new TestRadio(std::move(owned), settings);
    TEST_ASSERT_TRUE(radio->init());
    radio->runOnce();
}

void tearDown()
{
    delete radio;
    delete hook;
    delete capture;
    router = nullptr;
    delete mockService;
    service = nullptr;
    delete airTime;
    airTime = nullptr;
    Time::useRealClock();
}

static meshtastic_MeshPacket *outgoing(PacketId id = 1, size_t length = MAX_RADIO_PAYLOAD_LEN)
{
    auto *p = packetPool.allocZeroed();
    TEST_ASSERT_NOT_NULL(p);
    p->from = 0x01020304;
    p->to = 0x05060708;
    p->id = id;
    p->hop_limit = 3;
    p->hop_start = 5;
    p->want_ack = true;
    p->via_mqtt = true;
    p->next_hop = 8;
    p->relay_node = 4;
    p->channel = 0x42;
    p->tx_after = Time::getMillis();
    p->which_payload_variant = meshtastic_MeshPacket_encrypted_tag;
    p->encrypted.size = length;
    for (size_t i = 0; i < length; i++)
        p->encrypted.bytes[i] = static_cast<uint8_t>(i);
    return p;
}

static void tick(uint32_t advance = 1)
{
    Time::setTestMillis(Time::getMillis() + advance);
    radio->runOnce();
}

static std::vector<uint8_t> frameFor(const PacketHeader &header, size_t compactLength = 20, uint8_t port = 0,
                                     const char *destinationText = "MESH")
{
    uint8_t compact[256] = {}, ax25[272], kiss[548];
    std::memcpy(compact, &header, sizeof(header));
    Ax25UiCodec::Address source, destination;
    Ax25UiCodec::parseAddress("N0CALL-2", source);
    Ax25UiCodec::parseAddress(destinationText, destination);
    size_t rawLength = 0, kissLength = 0;
    TEST_ASSERT_EQUAL(Ax25UiCodec::Result::Ok,
                      Ax25UiCodec::encode(destination, source, compact, compactLength, ax25, sizeof(ax25), rawLength));
    TEST_ASSERT_EQUAL(KissCodec::Result::Ok, KissCodec::encode(port, ax25, rawLength, kiss, sizeof(kiss), kissLength));
    return {kiss, kiss + kissLength};
}

static void incoming(const std::vector<uint8_t> &bytes)
{
    pipeLink->incoming.insert(pipeLink->incoming.end(), bytes.begin(), bytes.end());
    tick();
}

void test_maximum_binary_packet_roundtrip_preserves_header_and_ciphertext()
{
    auto *p = outgoing();
    const auto expected = *p;
    pipeLink->chunk = 3;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(p));
    for (int i = 0; i < 300 && !radio->txGood; i++)
        tick();
    TEST_ASSERT_EQUAL(1, radio->txGood);
    TEST_ASSERT_EQUAL(1, hook->ids.size());
    incoming(pipeLink->written);
    TEST_ASSERT_EQUAL(1, capture->received.size());
    const auto &received = capture->received[0];
    TEST_ASSERT_EQUAL_HEX32(expected.from, received.from);
    TEST_ASSERT_EQUAL_HEX32(expected.to, received.to);
    TEST_ASSERT_EQUAL_HEX32(expected.id, received.id);
    TEST_ASSERT_EQUAL(expected.hop_limit, received.hop_limit);
    TEST_ASSERT_EQUAL(expected.hop_start, received.hop_start);
    TEST_ASSERT_TRUE(received.want_ack);
    TEST_ASSERT_TRUE(received.via_mqtt);
    TEST_ASSERT_EQUAL(expected.channel, received.channel);
    TEST_ASSERT_EQUAL(expected.next_hop, received.next_hop);
    TEST_ASSERT_EQUAL(expected.relay_node, received.relay_node);
    TEST_ASSERT_EQUAL(MAX_RADIO_PAYLOAD_LEN, received.encrypted.size);
    TEST_ASSERT_EQUAL_MEMORY(expected.encrypted.bytes, received.encrypted.bytes, expected.encrypted.size);
    TEST_ASSERT_FALSE(received.has_rx_rssi);
    TEST_ASSERT_EQUAL_FLOAT(0, received.rx_snr);
}

void test_partial_write_priority_change_releases_the_staged_packet()
{
    pipeLink->chunk = 1;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(outgoing(10, 1)));
    tick();
    auto *urgent = outgoing(11, 1);
    urgent->priority = meshtastic_MeshPacket_Priority_ACK;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(urgent));
    pipeLink->chunk = 4096;
    tick();
    TEST_ASSERT_EQUAL(10, hook->ids.at(0));
    TEST_ASSERT_TRUE(radio->findInTxQueue(urgent->from, 11));
    tick(5000);
    TEST_ASSERT_EQUAL(2, radio->txGood);
    TEST_ASSERT_EQUAL(11, hook->ids.at(1));
}

void test_invalid_ingress_is_rejected_before_packet_allocation()
{
    PacketHeader header = {};
    header.from = 42;
    incoming(frameFor(header, 15));
    incoming(frameFor(header, 256));
    incoming(frameFor(header, 20, 0, "OTHER"));
    incoming(frameFor(header, 20, 1));
    header.from = 0;
    incoming(frameFor(header));
    TEST_ASSERT_EQUAL(0, capture->received.size());
    header.from = 42;
    incoming(frameFor(header));
    TEST_ASSERT_EQUAL(1, capture->received.size());
    TEST_ASSERT_EQUAL(NO_NEXT_HOP_PREFERENCE, capture->received[0].next_hop);
    TEST_ASSERT_EQUAL(NO_RELAY_NODE, capture->received[0].relay_node);
}

void test_disconnect_discards_partial_rx_and_queued_tx_without_replay()
{
    PacketHeader header = {};
    header.from = 42;
    const auto bytes = frameFor(header);
    incoming({bytes.begin(), bytes.begin() + bytes.size() / 2});
    pipeLink->chunk = 1;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(outgoing()));
    tick();
    pipeLink->failRead = true;
    tick();
    TEST_ASSERT_EQUAL(MAX_TX_QUEUE, radio->getQueueStatus().free);
    TEST_ASSERT_EQUAL(1, hook->ids.size());
    pipeLink->failRead = false;
    tick(10000);
    pipeLink->written.clear();
    incoming({bytes.begin() + bytes.size() / 2, bytes.end()});
    TEST_ASSERT_EQUAL(0, capture->received.size());
    incoming(bytes);
    TEST_ASSERT_EQUAL(1, capture->received.size());
    TEST_ASSERT_TRUE(pipeLink->written.empty());
}

void test_cancel_partial_frame_closes_stream_and_releases_once()
{
    pipeLink->chunk = 1;
    auto *p = outgoing();
    const auto from = p->from;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(p));
    tick();
    TEST_ASSERT_TRUE(radio->cancelSending(from, 1));
    TEST_ASSERT_FALSE(pipeLink->connected);
    TEST_ASSERT_EQUAL(1, hook->ids.size());
    TEST_ASSERT_FALSE(radio->cancelSending(from, 1));
}

void test_backpressure_deadline_releases_all_frames()
{
    pipeLink->chunk = 0;
    TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(outgoing()));
    tick();
    tick(3001);
    TEST_ASSERT_FALSE(pipeLink->connected);
    TEST_ASSERT_EQUAL(1, hook->ids.size());
    TEST_ASSERT_EQUAL(0, radio->txGood);
}

void test_queue_bound_rejection_and_cancellation_ownership()
{
    for (unsigned id = 1; id <= MAX_TX_QUEUE; id++)
        TEST_ASSERT_EQUAL(ERRNO_OK, radio->send(outgoing(id)));
    TEST_ASSERT_EQUAL(ERRNO_UNKNOWN, radio->send(outgoing(100)));
    TEST_ASSERT_EQUAL(1, hook->ids.size());
    TEST_ASSERT_FALSE(radio->canSleep());
    TEST_ASSERT_TRUE(radio->removePendingTXPacket(0x01020304, 1, 4));
    radio->disable();
    TEST_ASSERT_EQUAL(MAX_TX_QUEUE + 1, hook->ids.size());
    TEST_ASSERT_TRUE(radio->canSleep());
}

void test_disconnected_and_disabled_send_consumes_except_should_release()
{
    pipeLink->connected = false;
    TEST_ASSERT_EQUAL(ERRNO_DISABLED, radio->send(outgoing()));
    auto *p = outgoing(2);
    p->to = NODENUM_BROADCAST_NO_LORA;
    TEST_ASSERT_EQUAL(ERRNO_SHOULD_RELEASE, radio->send(p));
    packetPool.release(p);
    TEST_ASSERT_EQUAL(1, hook->ids.size());
}

void test_configuration_and_timing_do_not_depend_on_lora_region()
{
    TEST_ASSERT_EQUAL(meshtastic_Config_LoRaConfig_RegionCode_UNSET, config.lora.region);
    TEST_ASSERT_TRUE(settings.valid());
    TEST_ASSERT_GREATER_THAN(2500, radio->getPacketTime(255));
    auto *p = outgoing();
    TEST_ASSERT_GREATER_THAN(radio->getPacketTime(255) * 2, radio->getRetransmissionMsec(p));
    packetPool.release(p);
    settings.port = 16;
    TEST_ASSERT_FALSE(settings.valid());
    settings.port = 0;
    settings.source = "bad";
    TEST_ASSERT_FALSE(settings.valid());
    settings.source = "N0CALL";
    settings.tcpPort = 0;
    TEST_ASSERT_FALSE(settings.valid());
    settings.tcpPort = 8001;
    settings.address = "::1";
    TEST_ASSERT_TRUE(settings.valid());
    settings.address = "hostname";
    TEST_ASSERT_FALSE(settings.valid());
}
#else
void setUp() {}
void tearDown() {}
#endif

void setup()
{
    initializeTestEnvironment();
    UNITY_BEGIN();
#if HAS_KISS_RADIO
    RUN_TEST(test_maximum_binary_packet_roundtrip_preserves_header_and_ciphertext);
    RUN_TEST(test_partial_write_priority_change_releases_the_staged_packet);
    RUN_TEST(test_invalid_ingress_is_rejected_before_packet_allocation);
    RUN_TEST(test_disconnect_discards_partial_rx_and_queued_tx_without_replay);
    RUN_TEST(test_cancel_partial_frame_closes_stream_and_releases_once);
    RUN_TEST(test_backpressure_deadline_releases_all_frames);
    RUN_TEST(test_queue_bound_rejection_and_cancellation_ownership);
    RUN_TEST(test_disconnected_and_disabled_send_consumes_except_should_release);
    RUN_TEST(test_configuration_and_timing_do_not_depend_on_lora_region);
#endif
    exit(UNITY_END());
}
void loop() {}
