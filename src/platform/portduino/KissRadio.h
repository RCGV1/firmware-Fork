#pragma once

#include "KissConfig.h"
#include "KissLink.h"
#if HAS_KISS_RADIO
#include "MeshPacketQueue.h"
#include "RadioInterface.h"
#include "concurrency/OSThread.h"
#include "mesh/transport/Ax25UiCodec.h"
#include "mesh/transport/KissCodec.h"

class KissRadio : public RadioInterface, protected concurrency::OSThread
{
  public:
    KissRadio(std::unique_ptr<KissLink> link, const KissRadioConfig &settings);
    ~KissRadio() override;
    using RadioInterface::disable;
    bool init() override;
    bool reconfigure() override;
    ErrorCode send(meshtastic_MeshPacket *p) override;
    meshtastic_QueueStatus getQueueStatus() override;
    bool cancelSending(NodeNum from, PacketId id) override;
    bool findInTxQueue(NodeNum from, PacketId id) override;
    bool removePendingTXPacket(NodeNum from, PacketId id, uint32_t hopLimitLt) override;
    void clampToLateRebroadcastWindow(NodeNum from, PacketId id) override;
    bool canSleep(bool deepSleep = false) override;
    bool sleep() override;
    using RadioInterface::getPacketTime;
    uint32_t getPacketTime(uint32_t totalPacketLen, bool received = false) override;
    uint32_t rxGood = 0, rxBad = 0, txGood = 0, txDrop = 0;

  protected:
    int32_t runOnce() override;
    void applyModemConfig() override;

  private:
    void disconnect();
    void releaseFrame(meshtastic_MeshPacket *p);
    void scheduleTx();
    void serviceTx();
    void receiveFrame();
    bool remove(NodeNum from, PacketId id, bool normal, bool late, uint8_t hopLimitLt = 0);
    std::unique_ptr<KissLink> link;
    KissRadioConfig settings;
    meshtastic::transport::Ax25UiCodec::Address source, destination;
    MeshPacketQueue txQueue{MAX_TX_QUEUE};
    uint8_t rxFrame[meshtastic::transport::Ax25UiCodec::MAX_FRAME_LENGTH] = {};
    meshtastic::transport::KissParser parser{rxFrame, sizeof(rxFrame)};
    uint8_t txFrame[2 * sizeof(rxFrame) + 4] = {};
    size_t txLength = 0, txOffset = 0;
    meshtastic_MeshPacket *scheduled = nullptr;
    uint32_t dueMs = 0, busyUntilMs = 0, writeProgressMs = 0, lastOpenMs = 0;
    uint32_t reconnectMs = 250;
    bool attempted = false, busy = false;
};
#endif
