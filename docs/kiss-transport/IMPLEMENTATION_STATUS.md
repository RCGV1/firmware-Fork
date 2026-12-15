# AX.25/KISS implementation status

The native Portduino backend carries compact Meshtastic packets in AX.25 UI frames over a TCP KISS connection. It includes portable AX.25 and KISS codecs, a virtual packet medium, a UV-PRO Bluetooth bridge, and validation tools for native daemons and Dire Wolf. The native backend is selected with `Lora.Module: kiss`.

## Validation

| Check                            | Result                                                                                                                                                                                                      |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Full Linux native coverage suite | 121/121 suites, 2,228 test cases, all CLEAN under ASan/LSan at firmware snapshot `562e06ae3`                                                                                                                |
| Native configuration regression  | 170/170 checks passed                                                                                                                                                                                       |
| Host tools                       | 46 tests passed, including macOS known-peripheral retrieval                                                                                                                                                 |
| Native daemon integration        | 29 checks passed across three daemons, including multihop routing, retries, reconnect and payload limits                                                                                                    |
| Independent interoperability     | Dire Wolf verified AX.25 framing and offline AFSK round trips                                                                                                                                               |
| UV-PRO tuning and AX.25          | BLE KISS tuning confirmed at two frequencies by independent RF decodes. HackRF-to-UV-PRO and UV-PRO-to-HackRF frames matched byte for byte                                                                  |
| Licensed amateur mode            | Cleartext Meshtastic messages crossed the RF bench in both directions. Official Meshtastic Web displayed positive delivery status after RF acknowledgment                                                   |
| Maximum licensed-mode frame      | A 232-byte binary application payload filled a 255-byte compact Meshtastic packet and a 271-byte AX.25 frame before FCS. Both directions passed exact byte comparison. The next byte was rejected before RF |
| Short-message latency            | Sender daemon to receiver daemon / RF acknowledgment measured 1.45 / 5.72 seconds from HackRF to UV-PRO and 4.59 / 6.24 seconds from UV-PRO to HackRF on clean trials                                       |

The full native gate predates the host-only BLE bridge update. The RF harness linked two isolated native daemons through a UV-PRO BLE KISS endpoint and a HackRF/Dire Wolf endpoint. Raw captures and machine-specific bench setup are recorded separately.

## Remaining validation

Measure sustained delivery, first-pass packet loss, and physical reconnect recovery under controlled attenuation. Keep plain AX.25 as the interoperability baseline. Compare short-frame FX.25 reception and airtime on capable modems before considering an opt-in mode.

See [setup](MACOS_SETUP.md), [hardware validation](HARDWARE_VALIDATION.md), and [test plan](TEST_PLAN.md).
