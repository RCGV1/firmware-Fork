# Native AX.25/KISS transport

Portable codecs and host tools are integrated into a native `KissRadio` backend. Select `Lora.Module: kiss` to carry the existing compact Meshtastic radio frame over AX.25 UI and TCP KISS. The existing Router owns delivery, encryption, ACKs and retries. Default LoRa selection is unchanged. Physical TNC/RF operation remains unverified.

- [Architecture and upstream code map](ARCHITECTURE.md)
- [Wire profile and codec contracts](PROTOCOL.md)
- [Reproducible Apple Silicon setup and commands](MACOS_SETUP.md)
- [Automated tests and independent modem validation](TEST_PLAN.md)
- [UV-PRO research and manual hardware procedure](HARDWARE_VALIDATION.md)
- [Executed checks, limitations and file inventory](IMPLEMENTATION_STATUS.md)
- [Remaining validation and hardware work](NEXT_STEPS.md)

Start with `MACOS_SETUP.md`, including the native backend configuration and real-daemon validation command. Ordinary codec and simulator development requires no Docker or physical radio. Both the bridge and test client require an explicit `--allow-transmit` option before forwarding host data toward a TNC. Live software validation connects three native daemons to localhost virtual endpoints.

The experimental RF profile is destination `MESH-0`, source supplied by the operator, two-address AX.25 UI (`03 F0`), and the existing compact Meshtastic radio bytes as the information field. Neither `MESH` nor PID `F0` is a permanent Meshtastic allocation. No extra application header is added.
