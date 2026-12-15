# UV-PRO research and physical validation

Phase 1 was software-only. The 2026-12-10 hardware follow-up verifies BLE software tuning and three exact CRC-valid AX.25 transmissions, independently decoded using HackRF/Dire Wolf. See `IMPLEMENTATION_STATUS.md` for the evidence record. The subsequent reverse test verified UV-PRO receive over BLE and cleartext Meshtastic messaging in both RF directions. The 232-byte licensed-mode application payload also passed in both RF directions.

## Evidence and uncertainties

| Subject                 | Evidence and present conclusion                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Firmware                | [BTECH's 0.7.11 announcement](https://baofengtech.com/btech-uv-pro-firmware-update-0-7-11-kiss-mode-now-built-in/) establishes built-in KISS mode. Its menu is General Settings -> KISS TNC, with enable, TX delay and tail controls. This is a documented floor for that menu, not a verified BLE TX minimum.                                                                                                                                                                   |
| Later firmware          | [Official release history](https://baofengtech.com/uv-pro-firmware-changelog/) lists 0.8.15 open-squelch KISS improvements, 0.9.2 separate KISS TX/RX frequencies/power, and 0.9.3 a transmit-interruption fix. The latest entry inspected on 2026-12-10 is 0.9.3, June 2026. Record the actual radio version; do not infer hardware success from these release notes. No firmware update/reset was performed.                                                                   |
| BLE UUIDs               | [BLE KISS API](https://github.com/hessu/aprs-specs/blob/master/BLE-KISS-API.md) specifies service `00000001-ba2a-46c9-ae49-01b0961f68bb`, host-write `00000002-ba2a-46c9-ae49-01b0961f68bb`, notification `00000003-ba2a-46c9-ae49-01b0961f68bb`. The bridge checks this service and its properties. These are protocol UUIDs, not proof this radio implements working TX on a particular firmware.                                                                              |
| Conflicting BLE reports | [UVProTermBT's primary investigation](https://github.com/chengmania/UVProTermBT/blob/master/docs/PROTOCOL.md) reports an advertised BLE KISS service but no RF after writes on its tested device, and a working Classic SPP RX path. [kiss-tnc-bridge](https://github.com/kotfu/kiss-tnc-bridge) describes this radio family as BLE KISS compatible. These reports do not establish matching firmware or byte-for-byte TX support. Treat RX and TX as separate acceptance tests. |
| Existing bridge         | `kiss-tnc-bridge`'s daemon is Linux-only; its macOS companion tooling manages external M5 devices. It is not a native macOS radio bridge for this setup. [tncd](https://github.com/ben-kuhn/tncd) can use a paired macOS `/dev/cu.*` SPP serial device. Its availability is useful, but its default behavior does not provide this phase's explicit receive-only gate and test fixtures. The small local bridge adds those development controls.                                 |
| Benshi control          | [benlink](https://github.com/khusmann/benlink) implements Benshi control/audio protocol. Its `00001100/1101/1102-d102-11e1-9b23-00025b00a5a5` GATT services are not the BLE KISS service. Do not send KISS frames to them. Its RFCOMM socket implementation is not proof of native macOS operation: the tested Homebrew Python has neither `AF_BLUETOOTH` nor `BTPROTO_RFCOMM`.                                                                                                  |
| Classic alternative     | Pair manually and inspect whether macOS creates an SPP `/dev/cu.*` endpoint. Use that explicit path with `--serial`. Do not guess RFCOMM channel numbers or use Linux `rfcomm`, BlueZ or D-Bus instructions on macOS. If no serial device appears, native IOBluetooth SPP work or a suitable external bridge is still needed.                                                                                                                                                    |
| Write sizing            | [Bleak](https://bleak.readthedocs.io/en/latest/api/client.html) supports native CoreBluetooth. The bridge uses explicit device UUIDs, notifications, sequential write-with-response, and conservative 20-byte fragments; `--write-size` may be changed only after testing. There is no validated UV-PRO MTU/write-size guarantee here.                                                                                                                                           |
| Packet behavior         | `MESH` destination and BLE TX are verified for three 35-byte ASCII UI frames. The 271-byte frame passed in both directions with byte-exact binary payloads. Back-to-back reliability, channel access and automatic PTT timing remain unverified. TNC operation normally owns PTT/HDLC/FCS, but the radio's observed behavior must be measured.                                                                                                                                   |

## Current radio mode and transport setup

[BTECH's August 2026 setup guide](https://baofengtech.com/using-the-btech-uv-pro-with-winlink-tutorial/) requires KISS TNC enabled, the separate Digital Mode disabled, and other radio apps closed. Pairing mode alone does not establish that combination. Use the verified BLE KISS path on this Mac. `/dev/cu.UV-PRO` accepts opens/writes while the physical link remains disconnected; native SPP is refused. A successful serial open is insufficient evidence of a Bluetooth connection.

For a known macOS peripheral, `--device MACOS_UUID` first retrieves it from CoreBluetooth, retaining its owning manager, before falling back to advertisement discovery. A paired radio may be connectable even when absent from `--scan`; the local hardware `preflight.json` records this radio's UUID. The verified BLE path also returns radio-control replies on the separate Benshi service.

Software tuning is supported through the command below; manual channel selection is not required for this workflow. Firmware 0.9.2 introduced separate KISS TX/RX frequency and power settings. Do not infer effective KISS frequency from a completed host write or the normal VFO display alone.

The [hardware-command reference](https://github.com/islandmagic/kiss-tnc-hw-cmd) describes SetHardware command `0x06`, subcommand `0xEA`, followed by a four-byte big-endian frequency in Hz, for this family on firmware 0.7.11+. For 145.550 MHz the unescaped KISS bytes are `C0 06 EA 08 AC EA B0 C0`; for 145.575 MHz they are `C0 06 EA 08 AD 4C 58 C0`. Both frequencies were independently verified through RF decodes after software tuning. The reference specifies no acknowledgement. Verify the effective RF frequency independently before relying on this override. Restore subcommand `0xEB` returns to the radio's own frequency. These hardware commands are outside the portable data-only codec and require the bridge's explicit write authorization. The command is also implemented by [APRS & Packet](https://github.com/michalsiman/aprs-kiss-app/blob/1c1a1f35530f10edcd251734bf7ef2f7242497f5/src/aprs_kiss_core/ax25.py); [independent UV-PRO testing](https://github.com/islandmagic/kiss-tnc-hw-cmd/issues/1) reports effective retuning. Send frequency changes while the transmitter is idle. A tune-only test must contain this control frame alone, with no command `0x00` data frame or PTT command.

## Receive-only connection

First use an appropriate receive setup with transmit inhibited on the radio where possible. Disable autonomous APRS beacons/other automatic transmission independently of this bridge. The software gate controls this bridge's writes; it cannot inhibit transmissions initiated by the radio itself or other applications. Close other radio-control apps before testing.

```sh
.venv-kiss/bin/python tools/kiss/uvpro_kiss_bridge.py --scan
# macOS returns a CoreBluetooth UUID, not a Bluetooth MAC address.
.venv-kiss/bin/python tools/kiss/uvpro_kiss_bridge.py --device DEVICE_UUID --verbose
# Alternatively, only if the paired SPP device exists:
ls /dev/cu.*
.venv-kiss/bin/python tools/kiss/uvpro_kiss_bridge.py --serial /dev/cu.EXACT_RADIO_DEVICE --verbose
```

The default listener is `127.0.0.1:8001`, one TCP client at a time. No enable/configuration command is sent to the radio. Expect a connection status message and `transmit DISABLED`. The bridge fails if the expected BLE service/characteristics are absent; it does not silently substitute control services. Bluetooth authorization and pairing are manual macOS actions.

Connect a receiver:

```sh
.venv-kiss/bin/python tools/kiss/kiss_test_client.py --port 8001 --count 1 --timeout 120 --output /tmp/uvpro-received.ax25
```

From the other standard TNC (TM-D710G, Mobilinkd or Dire Wolf), manually transmit a known permitted AX.25 UI frame. A notification can contain a partial KISS frame or several frames. Expect logs of the complete received bytes and a saved raw AX.25 file. Verify it against the source fixture, including escaped `C0`/`DB` information bytes. If the comparator TNC strips or changes C bits or payload, record the exact difference.

## Prepare binary vectors offline

Use your assigned source identity in place of the example callsign.

```sh
export KISS_CALLSIGN=YOURCALL-0
mkdir -p /tmp/uvpro-vectors
.venv-kiss/bin/python - <<'PY'
from pathlib import Path
for size in (16, 64, 128, 200, 255, 256):
    Path(f"/tmp/uvpro-vectors/payload-{size}.bin").write_bytes(bytes(range(size)))
PY
for size in 16 64 128 200 255 256; do
  .pio/kiss-codecs-llvm/codec_fixture "$KISS_CALLSIGN" MESH \
    "/tmp/uvpro-vectors/payload-$size.bin" \
    "/tmp/uvpro-vectors/frame-$size.ax25" \
    "/tmp/uvpro-vectors/frame-$size.kiss"
done
```

This creates files only. The 256-byte vector contains every possible byte; the others test realistic packet sizes. Information length 255 corresponds to the existing maximum Meshtastic radio representation; 256 is this codec's configured maximum. AX.25 lengths are information + 16, excluding FCS.

## Explicit RF test

A licensed operator must select a permitted frequency/emission and coordinate a quiet local test channel or properly isolated attenuated bench link. **Do not use the national APRS frequency for experimental Meshtastic traffic.** Use the station's assigned identification and comply with local identification requirements. For US operation, see [47 CFR 97.119](https://www.ecfr.gov/current/title-47/chapter-I/subchapter-D/part-97/subpart-B/section-97.119); transmissions at the end of a communication and at least every ten minutes need appropriate identification. Choose operation consistent with the relevant national rules/band plan.

Amateur traffic must be publicly readable; do not put private data into these vectors or transmit messages encrypted to obscure meaning. See [47 CFR 97.113(a)(4)](https://www.ecfr.gov/current/title-47/chapter-I/subchapter-D/part-97/subpart-B/section-97.113). Existing Meshtastic encryption is unchanged; Phase 1 is not an authorization to send encrypted MeshPackets over amateur RF. Phase 2 needs an explicit licensed/cleartext operating configuration.

Only after the operator has prepared the radio/channel and authorized TX, restart the bridge with opt-in:

```sh
.venv-kiss/bin/python tools/kiss/uvpro_kiss_bridge.py --device DEVICE_UUID --allow-transmit --verbose
# Or use --serial /dev/cu.EXACT_RADIO_DEVICE instead of --device.
```

Connect a known-good receiving TNC to a separate local TCP endpoint (e.g. 8002). Start its capture before sending, then compare the full raw frame:

```sh
.venv-kiss/bin/python tools/kiss/kiss_test_client.py --port 8002 \
  --expect-frame /tmp/uvpro-vectors/frame-16.ax25 --output /tmp/uvpro-rf-16.ax25 --count 1 --timeout 120
# In a separate terminal, send exactly one authorized fixture through the UV-PRO:
.venv-kiss/bin/python tools/kiss/kiss_test_client.py --port 8001 \
  --send-frame /tmp/uvpro-vectors/frame-16.ax25 --allow-transmit --count 0
```

Repeat manually for each prepared length. The information field must match byte-for-byte; preserve full captures and note any radio-added bytes. Repeat in the opposite direction using the other station's callsign. A successful TCP send or BLE write alone is not a pass: require decoded RF at the opposite TNC.

For back-to-back frames, start the receiver with `--count 2` and use sender `--repeat 2 --interval 0`. For latency, compare host send/receive timestamps on the same clock and repeat under an idle channel. Measure PTT acquisition separately with a scope, RF detector or time-aligned audio/LED capture; host timestamps alone do not measure PTT.

## Acceptance record

Record radio firmware, macOS version, bridge backend, GATT properties or serial path, tested write size, station identities, TNC software/version, RF settings, TX delay/tail, squelch/BCL settings and whether the radio echoes its own TX to the host. Such echoes are not proof of reception by another station.

| Check                  | Required evidence                                                                                                                                                       |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| BLE/Classic connection | Explicit device/path, status log, discovered properties; no TX during discovery                                                                                         |
| KISS RX                | Known over-air frame captured intact over notifications/serial                                                                                                          |
| KISS TX                | Opposite independent TNC decodes the transmitted raw frame                                                                                                              |
| Non-APRS destination   | `MESH-0` preserved, not rewritten to an APRS destination                                                                                                                |
| Binary transparency    | Exact comparison for 00-FF, particularly NUL/C0/DB/FF                                                                                                                   |
| Size sweep             | 16/64/128/200/255/256 information bytes; record each as pass/fail                                                                                                       |
| Maximum size           | Largest repeatedly successful size in **both** directions, with header/FCS convention stated; success at 256 establishes at least 256, not the radio's absolute maximum |
| Queue/channel access   | Back-to-back results, busy-channel behavior, drops/duplicates, idle-to-TX delay and PTT timing                                                                          |
| Disconnect             | Interrupt Bluetooth mid-frame; TCP closes and bridge exits; no saved TX replay                                                                                          |
| Reconnect              | Restart bridge, reconnect receiver, rerun one fixture; default remains receive-only without opt-in                                                                      |

An absolute hardware maximum above this phase's 256-byte information cap requires a separate deliberate probe tool/profile and repeated independent reception. Do not raise the portable codec limit based solely on a vendor claim or an accepted host write.

```mermaid
sequenceDiagram
    participant Client as Local test client
    participant Bridge as Local bridge
    participant BT as CoreBluetooth or SPP serial
    participant Radio as UV-PRO TNC
    participant Peer as Independent AX.25 TNC
    Note over Client,Radio: Receive-only by default, no initialization writes
    Peer->>Radio: Known AX.25 RF packet
    Radio->>BT: KISS fragments
    BT->>Bridge: Notification/read chunks
    Bridge->>Client: Unmodified stream bytes
    Note over Client,Radio: Operator explicitly opts into transmit on both tools
    Client->>Bridge: KISS bytes
    Bridge->>BT: Sequential bounded writes
    BT->>Radio: Reassembled KISS data
    Radio->>Peer: Modulated RF, TNC controls PTT
    Peer-->>Client: Independent capture and byte comparison
```
