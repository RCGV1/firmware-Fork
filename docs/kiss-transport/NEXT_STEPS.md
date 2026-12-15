# KISS backend follow-up

The native `KissRadio` backend is implemented. Use `MACOS_SETUP.md` for configuration and the real-daemon validation command; `IMPLEMENTATION_STATUS.md` records executed checks and the tested source revision.

## Maintain the software gates

After code changes, run the complete unfiltered Linux coverage suite, the native build, a representative embedded LoRa build, codec/host tests and independent AFSK checks. Run `tools/kiss/validate_meshtasticd.py` against the actual native binary. Preserve its JSON result, medium trace and node logs separately from source.

The live validator uses three distinct native daemons and an A-B/B-C topology with no A-C link. It checks key discovery, PKI text messages, text broadcasts, routed binary application data, remote ACKs, retries after loss, duplicate suppression, reconnect recovery and the compact-frame size boundary. B's existing Router performs relaying; the medium does not route or repeat packets automatically.

## Validate a physical TNC and UV-PRO

Follow `HARDWARE_VALIDATION.md` before claiming RF interoperability. Record actual radio firmware/backend, binary and non-APRS transparency, maximum raw frame size, back-to-back behavior, reconnect behavior and independently observed RF output.

Use the same native TCP backend against the local bridge, initially receive-only. The bridge requires `--allow-transmit` before forwarding any host bytes. Before authorized RF TX, configure the operator's station identity and licensed/cleartext policy through the existing Meshtastic controls. No radio or Bluetooth hardware was used by the software validation.

Measure TNC channel-access and on-air delays, then set `Bitrate`, `TxDelayMs` and `TxTailMs` conservatively. These values estimate airtime and mesh retry timing; they do not program PTT, frequency, modem mode or TNC persistence. Test real half-duplex/channel-access behavior separately: the virtual medium has no collisions or carrier sensing.

If BLE writes produce no independently received RF, record that distinction and try an OS-provided Classic SPP serial endpoint. Do not substitute APRS text or a proprietary envelope for the standard binary frame.

## Current integration boundaries

- One selected native radio backend; no simultaneous LoRa/KISS forwarding.
- Two-address AX.25 UI only, with no connected AX.25, digipeater TX or extra link-layer retries.
- Numeric IPv4/IPv6 TCP endpoints; no DNS, production Bluetooth or serial firmware connection.
- Existing compact frame ceiling and crypto/routing behavior are preserved. Physical endpoints require an operator-established frame limit.
- The existing primary-radio `TRANSPORT_LORA` tag is retained for routing/ACK/duplicate semantics. A distinct KISS display label would require a separate schema/client change.
- RSSI/SNR are unavailable through this KISS profile; the backend leaves receive measurements absent rather than inventing them.
