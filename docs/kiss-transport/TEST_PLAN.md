# Test plan

Executed results are recorded in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). Commands are reproducible in [MACOS_SETUP.md](MACOS_SETUP.md). A CI workflow, `.github/workflows/test_kiss_transport.yml`, runs standalone codec tests, host tests and fuzzing on Linux/macOS, plus offline Dire Wolf interoperability on macOS. The workflow has been authored but has not been run on GitHub.

## AX.25 unit coverage

`test/test_ax25_ui_codec/test_main.cpp` checks the independent command fixture, callsign padding and all SSIDs, six-character addresses, invalid/null/unterminated callsigns, invalid SSIDs, exact extension/C bits, control/PID, empty information, every length 0-256 and every byte value, oversize/no-write bounds, truncated headers, malformed shifted characters/padding/reserved bits, unsupported address lists/control/PID, rejected legacy C pairs, and accepted v2 response pairs. Returned views are cleared on rejection.

The 20-byte fixture in `test_known_command_vector()` is independently reproduced by Dire Wolf's `ax25_u_frame(cr_cmd, frame_type_U_UI, P/F=0, PID=F0)` rather than by decoding our own encoding. `validate_direwolf.py` repeats that comparison for eight information lengths using independently constructed frames and independent address/type/PID extraction.

## KISS unit coverage

`test/test_kiss_codec/test_main.cpp` checks a fixed escaped vector, all byte values on every port (including escaped port 12 type), every possible split position, split escapes, repeated/concatenated frames, delimiter-only versus type-only empty frames, unsupported commands, invalid/dangling escapes, oversize/drop/recovery, ignored pre-delimiter noise, output-size arithmetic, canaries around bounded storage, and 200,000 seeded random input bytes.

Streaming state lives in the parser rather than a TCP read. Consumers handle `Event::Frame` immediately. Tests deliberately deliver chunks on either side of every possible boundary; there is no assumption that reads align with frames.

`fuzz_codecs.cpp` feeds arbitrary input to both decoders and checks valid KISS encode/decode invariants. Build with `KISS_FUZZER=ON`; the recorded run used ASan/UBSan and 100,000 libFuzzer executions with `-max_len=4096`. A finite run is not proof of absence of all bugs. Keep crash inputs as regression fixtures if later found.

## Simulator and bridge tests

The Python suite uses real ephemeral localhost TCP ports, with no external service:

- Two-way and three-station delivery; no default self delivery; all bytes and port 12.
- A-B-C topology without A-C delivery or simulated routing.
- Configured delay/bitrate, seeded loss and duplication, 100% loss and 100% duplication.
- Offline clients, reconnect identity, discarded partial streams, coalesced frames and fragmented writes/reads.
- Simultaneous clients, occupied-station rejection, malformed/oversize recovery and empty payloads.
- Bounded queues and graceful shutdown with active clients and delayed deliveries.
- Raw Bluetooth/serial bridge byte preservation, default receive-only blocking of **all** outbound client bytes including control commands, explicit transmit opt-in, fragmented BLE response writes, disconnect/reconnect and overflow closure.

Bridge backend tests are fake: no BLE scan, pairing, GATT exchange or actual serial device is exercised. Test-only transmit flags do not authorize the agent to operate physical radios.

## Independent AFSK test

For information lengths 0, 4 (the exact independent fixture), 16, 64, 128, 200, 255 and 256:

1. `codec_fixture` constructs our AX.25 and KISS frames from binary files.
2. `direwolf_oracle.c`, linked with Dire Wolf AX.25/KISS implementations, independently builds the expected frame and checks every byte. It also independently extracts addresses, command classification, UI/PID and information, and parses KISS byte by byte.
3. `direwolf_raw_generator.c` supplies our **raw frame** to Dire Wolf's `gen_packets` waveform path. Only the text-input constructor is substituted; no modem/framing algorithms are reimplemented.
4. Unmodified `atest -B 1200 -h` decodes the WAV; the script parses the hex dump and compares the complete frame (therefore also the information) byte for byte.

This validates standard 1200-baud AFSK with independent HDLC/FCS processing and arbitrary binary information. It is an offline modem test, not an audio-device loopback, physical RF-channel test, or UV-PRO certification. The virtual medium itself operates on packet bytes and does not model AFSK, capture effects, fading, collisions, half duplex or carrier sense.

## Regression boundaries

Build upstream before adding code and build native firmware afterward. Run the canonical complete Linux native suite when Docker is operational; relevant upstream suites include `test_radio`, `test_transparent_radio`, `test_transparent_mode` and `test_serial`. The new codec Unity suites are also discoverable by the upstream Linux harness. Run an existing LoRa target such as `heltec-v3` without uploading. Review shared firmware changes for the native backend factory, configuration hook and native key-generation eligibility; keep crypto algorithms and routing unchanged.

Portability checks compile codec code with `-fno-exceptions -fno-rtti`, strict conversion warnings, ASan and UBSan. The codecs add no library dependencies or platform macros. Python/Bleak/serial dependencies remain entirely under host tooling. Embedded-link success must be reported separately from source portability if a cross compiler or platform package is unavailable.

## Native backend and real messaging

`test/test_kiss_radio` exercises `KissRadio` through an in-memory nonblocking link under the normal Linux coverage harness. It pins maximum compact-frame round trips, header reconstruction, partial writes with priority changes, ingress validation, queue ownership, cancellation, reconnect boundaries, backpressure deadlines and timing independent of a LoRa region. The full unfiltered native run remains the regression gate.

`bin/test-config-check.sh` includes KISS fixtures for accepted settings and YAML output, rejected settings on normal startup, unknown nested keys and a malformed KISS mapping.

`tools/kiss/validate_meshtasticd.py` uses the real native binary and the normal TCP client API with three separate VFS directories. The topology permits only A-B and B-C. It verifies PKI key discovery and text messages, broadcasts, routed binary application data and destination ACKs, Router retries after dropped transmissions, application duplicate suppression, recovery of an in-flight packet after TCP reconnect, and the maximum compact frame. The one-byte-larger application packet must return `TOO_LARGE` without reaching the medium. The CI workflow builds a sanitized Linux daemon and runs this validator separately from the codec/host tests.

This verifies software messaging through a virtual packet medium. It does not validate a physical TNC, UV-PRO Bluetooth behavior, RF channel access, carrier sensing, half-duplex behavior or regulatory settings. Follow `HARDWARE_VALIDATION.md` for physical tests.
