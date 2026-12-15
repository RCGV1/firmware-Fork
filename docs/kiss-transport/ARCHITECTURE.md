# Architecture

Inspected upstream `develop` commit **8fe849e87e807ea0b7a374d38beae55b522ee62f**. All files requested for inspection exist at this revision, including the four `TransparentRadio`/`TransparentLink` files. References below are to that revision, not a moving branch. The current language standard is C++20; the new codecs also compile as C++17.

## Existing contract and integration points

| File and line                                     | Symbols and findings                                                                                                                                                                                                                                                                                                                                                                     |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/mesh/RadioInterface.h:21`                    | `MAX_LORA_PAYLOAD_LEN=255`, `MESHTASTIC_HEADER_LENGTH=16`. `PacketHeader` at line 36 contains `to`, `from`, `id`, flags, channel hash, next-hop and relay-node bytes. `RadioBuffer` at line 63 has 256 bytes of storage, but the on-air ceiling remains **255**, with **239** encrypted payload bytes (`MAX_RADIO_PAYLOAD_LEN`, line 74).                                                |
| `src/mesh/RadioInterface.h:206`                   | `send(MeshPacket*)` consumes ownership and must not stall. `getQueueStatus`, cancellation, queue search, late-rebroadcast adjustment, sleep, initialization, reconfiguration and timing hooks are part of the contract. `encodeRadioBuffer` is available at line 336.                                                                                                                    |
| `src/mesh/RadioInterface.cpp:1687`                | `encodeRadioBuffer()` writes the compact header plus `MeshPacket.encrypted.bytes`; it does **not** serialize a complete MeshPacket protobuf. It assumes an encoded packet, nonzero sender, clamps hop limit, and currently truncates excessive payload length defensively. `beginSending()` at 1679 additionally claims `sendingPacket`.                                                 |
| `src/mesh/RadioInterface.cpp:1668`                | `deliverToReceiver()` transfers the packet to `Router::enqueueReceivedMessage()`, currently marks it `TRANSPORT_LORA`, and does nothing if no router exists. A future backend must define its teardown/early-start ownership behavior.                                                                                                                                                   |
| `src/mesh/RadioInterface.cpp:384`                 | `initLoRa()` is the **actual radio factory**. It already selects `TransparentRadio` (395), native `SimRadio` (434), or a RadioLib hardware implementation. The factory is not in a `MeshRadio.cpp`; `MeshRadio.h` declares the shared entry point.                                                                                                                                       |
| `src/mesh/RadioInterface.cpp:820`                 | Packet-based timing dispatches to virtual length-based `getPacketTime()`. `getRetransmissionMsec()` (856), TX delays (872 onward), `init()` (1123), and `applyModemConfig()` (1478) retain LoRa assumptions. Timing hooks are not all virtual.                                                                                                                                           |
| `src/mesh/RadioLibInterface.cpp:274`              | `send()` enqueues; receive/IRQ/CAD and transmission completion are hardware-specific. `handleReceiveInterrupt()` (887, packet reconstruction at 995) validates size and nonzero sender, allocates with `packetPool.allocZeroed()`, copies header fields and encrypted payload, then delivers to the router. `finishSentPacket()` (860) handles release/notifications.                    |
| `src/mesh/Router.h:66`                            | Exactly one `std::unique_ptr<RadioInterface> iface`. `addInterface()` (81) replaces that selected interface. No multi-interface architecture is necessary.                                                                                                                                                                                                                               |
| `src/mesh/Router.cpp:61`                          | `packetPool` uses a dynamic allocator on Portduino and ESP32 and a static pool on other embedded targets (80). Do not `delete` packets or change allocator ownership.                                                                                                                                                                                                                    |
| `src/mesh/Router.cpp:365`                         | `enqueueReceivedMessage()` owns RX packets and releases older packets if its bounded queue is full. `Router::send()` (572) performs routing/security work and hands the encoded packet to `iface->send()` (723). The pre-send size check is at 715.                                                                                                                                      |
| `src/mesh/Router.cpp:1371`                        | Free function `perhapsEncode()` encodes `meshtastic_Data` and applies existing channel/PKI/security behavior; `perhapsDecode()` (1008) is the inverse. These are not RadioInterface methods. Keep them unchanged in this phase.                                                                                                                                                          |
| `src/mesh/ReliableRouter.cpp:27`                  | `ReliableRouter::send()` retains retransmission copies and routes via FloodingRouter/NextHopRouter. It uses interface timing. AX.25 must not add another acknowledgement or retransmission layer.                                                                                                                                                                                        |
| `src/platform/portduino/TransparentRadio.h:1`     | `TransparentRadio` composes a `TransparentLink` and maintains a state machine and bounded queue. Its source `send()` is at 99, `runOnce()` at 170, `forward()` at 622, and `deliverReceived()` at 644.                                                                                                                                                                                   |
| `src/platform/portduino/TransparentRadio.cpp:622` | This backend sends **ToRadio protobuf client API frames** to another Meshtastic device in transparent mode. Its handshake/configuration and `94 C3` stream framing are not KISS. Do not put AX.25 inside this API or reuse its handshake.                                                                                                                                                |
| `src/platform/portduino/TransparentLink.h:15`     | POSIX byte pipe interface with nonblocking read contract, open/close and full-write operation. Its factory (`TransparentLink.cpp:252`) selects serial or TCP, default API port 4403. It is gated to Linux/macOS, and its implementation includes deadline-bounded writes and async DNS. Useful reference for connection handling, not a reason to introduce inheritance into the codecs. |
| `src/platform/portduino/PortduinoGlue.h:196`      | `lora_transparent_device` config. `PortduinoGlue.cpp:490` has `portduinoSetup()`; `-s` chooses simulated radio before hardware initialization (527). Config parsing uses `Lora.Module` (1160) and `TransparentDevice` (1177); GPIO bypasses specially recognize transparent mode (933). Future KISS startup must also bypass GPIO/SPI initialization.                                    |
| `src/platform/portduino/SimRadio.cpp:400`         | Native simulated backend still uses LoRa airtime. It is a Meshtastic-specific simulator, not a generic TCP KISS network.                                                                                                                                                                                                                                                                 |
| `src/main.cpp:889`                                | Constructs `ReliableRouter`. `initLoRa()` is called at 1187, and the single interface is installed with `router->addInterface(std::move(rIf))` at 1255. LoRa bitrate logging at 1250 and sleep/startup assumptions need review in Phase 2.                                                                                                                                               |
| `test/README.md:1`                                | Unity tests provide `setup()` / `loop()` and must exit with `exit(UNITY_END())`. Pure codec suites avoid `TestUtil.h` and firmware singleton setup. The new tests retain this convention and add a standalone `main()` only under `KISS_CODEC_STANDALONE`.                                                                                                                               |
| `variants/native/portduino/platformio.ini:231`    | `native-macos` builds headless meshtasticd; `native-macos-debug` (298) adds ASan. macOS excludes Linux input/TFT pieces. Native Linux and coverage environments have their own isolation wrapper.                                                                                                                                                                                        |
| `bin/run-tests.sh:1`                              | Linux-only canonical regression harness, sanitizer verdict and suite/state accounting. `bin/test-native-docker.sh` runs it in a container. `bin/test-shards.py` discovers new test directories automatically.                                                                                                                                                                            |

## Original and implemented single-backend architecture

```mermaid
flowchart TD
    App[Existing applications and API] --> Service[MeshService]
    Service --> Router[ReliableRouter / Router]
    Router --> Interface[One RadioInterface]
    Interface --> Selected{Existing factory selection}
    Selected --> LoRa[RadioLib LoRa backend]
    Selected --> Sim[Portduino SimRadio]
    Selected --> Transparent[TransparentRadio]
    Transparent --> API[ToRadio/FromRadio byte link]
    API --> Remote[Meshtastic device in transparent mode]
```

```mermaid
flowchart TD
    App[Unchanged application API] --> Service[MeshService]
    Service --> Router[Existing Router]
    Router --> One[One selected RadioInterface]
    One --> Choice{Explicit native startup backend choice}
    Choice --> LoRa[Existing LoRa]
    Choice --> Kiss[KissRadio]
    Choice --> Future[Future modem]
    Kiss --> AX25[Ax25UiCodec]
    AX25 --> KISS[KissCodec / KissParser]
    KISS --> TCP[KissLink: nonblocking TCP]
    TCP --> TNC[External TNC or virtual medium]
```

The implemented native backend lives in `src/platform/portduino/KissRadio.*`, `KissLink.*` and `KissConfig.h`. It calls the existing `encodeRadioBuffer()` for TX, validates compact RX before allocating packets, and returns ownership through the existing packet pool and Router. One bounded queue and one staged KISS frame handle partial writes; connection loss discards pending TX and resets RX parsing. A partially written cancelled frame closes the connection. TCP connect/write deadlines and reconnect backoff use rollover-safe timing.

`applyModemConfig()` is now a virtual hook: LoRa implementations retain the existing configuration, while KISS sets its own relay slot and airtime estimate. KISS identity-key generation does not require a LoRa region. Cryptographic algorithms, packet formats and routing remain unchanged. The existing `TRANSPORT_LORA` value identifies primary-radio ingress for duplicate cancellation, ACK and neighbor handling; the schema has no KISS transport value. KISS does not invent RSSI/SNR values.

## Portable codec boundaries

Portable source is only `src/mesh/transport/{Ax25UiCodec,KissCodec}.{h,cpp}`. It includes standard size/integer/string headers, performs no allocation or I/O, and uses no exceptions. AX.25 borrows payloads; KISS parsing uses caller-owned bounded storage. Return errors explicitly and process a `Frame` event before feeding the next byte.

Python code under `tools/kiss/` is host tooling. It does not route Meshtastic packets, emulate MeshService, access firmware pools, or change firmware startup. The Python parser exists to service/test TCP tools; production firmware must reuse the C++ parser.

```mermaid
sequenceDiagram
    participant Next as Native KissRadio
    participant AX as AX.25 codec
    participant K as KISS codec
    participant Conn as Host/TNC connection
    participant TNC as External TNC
    Next->>AX: Existing compact radio bytes
    AX-->>Next: Destination + source + 03 F0 + bytes
    Next->>K: Arbitrary AX.25 bytes, selected TNC port
    K-->>Next: FEND + escaped type/frame + FEND
    Next->>Conn: Stream bytes, handle partial writes
    Conn->>TNC: TCP / serial / Bluetooth fragments
    Note over TNC: HDLC flags, FCS, bit stuffing, modulation, PTT
```
