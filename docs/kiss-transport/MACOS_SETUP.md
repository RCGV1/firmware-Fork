# Apple Silicon macOS setup

Validated locally on arm64 macOS 26.4.1, Xcode Command Line Tools, Python 3.14.6, CMake, Homebrew LLVM, PlatformIO 6.2.0 (isolated), and Dire Wolf 1.8.1. The preexisting global PlatformIO 6.1.19 successfully built `native-macos`, but the current ESP32 platform requires >=6.2.0. Ordinary codec development has no Docker dependency.

## Checkout and dependencies

Use a clean worktree from the recorded commit, preserving any other working tree:

```sh
git clone https://github.com/meshtastic/firmware
cd firmware
git switch -c codex/ax25-kiss-phase1 8fe849e87e807ea0b7a374d38beae55b522ee62f
git submodule update --init --recursive
# Apply the Phase 1 changes if starting from the upstream commit above.
xcode-select -p
brew install cmake llvm yaml-cpp libuv openssl@3 libusb argp-standalone pkg-config jsoncpp direwolf coreutils
# Optional HTTP API (not needed for codecs): brew install ulfius
python3 -m venv .venv-kiss
.venv-kiss/bin/python -m pip install -r tools/kiss/requirements.txt
```

No sudo, BlueZ, kernel AX.25 sockets or virtual audio devices are used. Python packages stay in the virtual environment; Homebrew packages provide native compiler/system libraries. The requirement file pins direct Python dependencies; capture `pip freeze` for an exact environment archive. Python >=3.11 is required by the host tools (`asyncio.timeout`); the executed configuration used 3.14.6.

## Portable codec tests

Fast Apple Clang build, without sanitizer runtime:

```sh
cmake -S tools/kiss -B .pio/kiss-codecs -DKISS_SANITIZERS=OFF
cmake --build .pio/kiss-codecs -j 4
ctest --test-dir .pio/kiss-codecs --output-on-failure --timeout 30
```

Sanitized tests and optional libFuzzer target:

```sh
cmake -S tools/kiss -B .pio/kiss-codecs-llvm \
  -DCMAKE_C_COMPILER="$(brew --prefix llvm)/bin/clang" \
  -DCMAKE_CXX_COMPILER="$(brew --prefix llvm)/bin/clang++" \
  -DKISS_SANITIZERS=ON -DKISS_FUZZER=ON
cmake --build .pio/kiss-codecs-llvm -j 4
ctest --test-dir .pio/kiss-codecs-llvm --output-on-failure --timeout 30
.pio/kiss-codecs-llvm/fuzz_codecs -runs=100000 -max_len=4096
```

CMake fetches Unity 2.6.1 with a verified SHA-256 and compiles only the two codecs plus test code. It does not build firmware or initialize a radio. On the tested macOS 26.4.1 host, Apple Clang ASan deadlocked during dynamic runtime initialization before `main()`; Homebrew LLVM ASan/UBSan worked. Use separate build directories when changing compilers or sanitizer options.

## Native KISS backend

Build the actual native daemon with the same isolated PlatformIO installation used for other builds. Keep its build directory separate:

```sh
PLATFORMIO_BUILD_DIR="$PWD/.pio/kiss-native-phase2" .venv-kiss/bin/pio run -e native-macos
```

Select one backend in the native YAML. This example connects station A to the virtual medium shown below; the source callsign is an offline example, not a station identity for RF use:

```yaml
Lora:
  Module: kiss
  KISS:
    Address: 127.0.0.1
    TcpPort: 8001
    Source: N0CALL-1
    Destination: MESH
    Port: 0
    Bitrate: 1200
    TxDelayMs: 300
    TxTailMs: 100
General:
  MACAddress: 02:00:00:00:01:01
  ConfigDirectory: ""
  AvailableDirectory: ""
```

`Address` accepts numeric IPv4 or IPv6; DNS is not used. `TcpPort` and `Source` are required. The other KISS values shown are defaults. `Port` is the TNC port (0-15). `Bitrate` (300-1,000,000), `TxDelayMs` and `TxTailMs` (0-10,000 each) estimate airtime and space queued frames; they do not configure the TNC. Allow for the TNC's actual channel-access delay when selecting these values. The backend sends data commands only, reconnects with bounded backoff, and discards pending packets after connection loss so the Router can retry them. LoRa SPI/GPIO are bypassed.

```sh
.pio/kiss-native-phase2/native-macos/meshtasticd --check -c /path/to/kiss-A.yaml
.pio/kiss-native-phase2/native-macos/meshtasticd -c /path/to/kiss-A.yaml -p 4403 -d /tmp/kiss-A-vfs
```

Give B and C different source SSIDs, MAC addresses, API ports and VFS directories; connect their KISS endpoints to TCP 8002 and 8003. Do not pass `-s`: that selects the separate `SimRadio` backend.

The automated validation creates its own fresh configurations, virtual endpoints and VFS directories. It runs real `meshtasticd` processes through the normal TCP client API, including PKI text DMs, text broadcasts, routed application delivery, remote ACKs, loss/retries, duplicate suppression, reconnect recovery and maximum-size frames:

```sh
.venv-kiss/bin/python -u tools/kiss/validate_meshtasticd.py \
  --binary .pio/kiss-native-phase2/native-macos/meshtasticd \
  --output .pio/kiss-evidence/native-messaging-new
```

The existing native configuration regression can also run on macOS with GNU `timeout`:

```sh
PATH="$(brew --prefix coreutils)/libexec/gnubin:$PATH" \
  bash bin/test-config-check.sh .pio/kiss-native-phase2/native-macos/meshtasticd
```

The output directory must not already exist. Keep its `results.json`, `medium.log` and per-node logs as evidence. No physical bridge or TNC is contacted by this command. Hardware testing still follows `HARDWARE_VALIDATION.md`, with an operator-configured identity and licensed/cleartext settings before authorized RF transmission.

## Python tools and virtual network

```sh
.venv-kiss/bin/python -m pytest -c tools/kiss/pytest.ini tools/kiss/tests
.venv-kiss/bin/python tools/kiss/virtual_kiss_medium.py \
  --station A:8001 --station B:8002 --station C:8003 \
  --link A:B --link B:C --delay 0.02 --seed 25 --log /tmp/kiss-medium.jsonl
```

Each endpoint permits one connected station. A second client to an occupied endpoint is rejected. Reconnecting to A reuses A's topology identity but no previous partial frame or queued RX data. Omit `--link` for a fully connected medium; links are bidirectional. Use `--loss 0.1`, `--duplicate 0.05` or `--bitrate 1200` to add impairment/approximate airtime. A fixed seed and the same transmit/connected-station event order reproduce random decisions; arbitrary concurrent scheduling is not guaranteed to repeat.

```mermaid
flowchart LR
    A[Station A] -->|TCP 8001 KISS transmission| Medium{Packet medium: A-B and B-C links}
    Medium -->|Deliver A's bytes on TCP 8002| B[Station B]
    Medium -.->|A-C blocked| C[Station C on TCP 8003]
    B -->|Only if B explicitly transmits a new frame| Medium
    Medium -->|B-C delivery for B's transmission| C
```

The diagram shows packet delivery decisions, not automatic forwarding through B or RF waveform processing.

For a manual packet demonstration, leave the simulator running and create a binary fixture:

```sh
.venv-kiss/bin/python -c 'from pathlib import Path; Path("/tmp/kiss-payload.bin").write_bytes(bytes(range(256)))'
.pio/kiss-codecs-llvm/codec_fixture N0CALL-15 MESH /tmp/kiss-payload.bin /tmp/kiss-frame.ax25 /tmp/kiss-frame.kiss
```

In another terminal, connect B first:

```sh
.venv-kiss/bin/python tools/kiss/kiss_test_client.py --port 8002 --expect-frame /tmp/kiss-frame.ax25 --count 1
```

Then send from A (the flag is required even for localhost simulation):

```sh
.venv-kiss/bin/python tools/kiss/kiss_test_client.py --port 8001 --send-frame /tmp/kiss-frame.ax25 --allow-transmit --count 0
```

B receives exactly 272 AX.25 bytes; C does not receive A's frame. B does not relay anything automatically. A future Meshtastic node at B will make routing decisions. Test identities must never be used to identify an actual RF station.

## Independent Dire Wolf validation

```sh
command -v direwolf kissutil gen_packets atest
git clone --depth 1 --branch 1.8.1 https://github.com/wb2osz/direwolf .pio/direwolf-source
.venv-kiss/bin/python tools/kiss/validate_direwolf.py \
  --direwolf .pio/direwolf-source \
  --codec-fixture .pio/kiss-codecs-llvm/codec_fixture \
  --output .pio/kiss-direwolf
cat .pio/kiss-direwolf/results.json
```

The script requires a clean tracked Dire Wolf tree at `a231971a652bfb574a4bae9a5d875fbce53d2267`. It builds upstream modem utilities, links an independent byte oracle, generates WAVs directly from our raw AX.25 frames, and compares every decoded byte. No audio is played; no soundcard, PTT device or network TNC is opened. WAVs, dumps and results stay under ignored `.pio/`.

| Utility       | Binary workflow                                                                                                                                                                                            |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `direwolf`    | Full software TNC with TCP KISS support; raw host frames include binary information. Do not start it against a real audio/PTT configuration during automated development.                                  |
| `kissutil`    | TCP KISS monitor/client; its CLI is TNC2 text-oriented, not a raw frame-file injector. Binary payload escapes are supported by its AX.25 text conversion, but this does not specify arbitrary raw headers. |
| `gen_packets` | TNC2 monitor text -> WAV. Its parser supports `<0xNN>` byte escapes, including NUL. It constructs its own addresses/C bits and cannot accept our complete raw frame directly.                              |
| `atest -h`    | WAV decoder with full raw-frame hex dump, allowing byte comparison without relying on printable payload output.                                                                                            |

The supplied adapter replaces only `gen_packets`' input-construction function at compile time. Original Dire Wolf HDLC/FCS, stuffing, AFSK and WAV code remains responsible for modulation. This avoids misleading text-only round trips and tests our C bits and binary payload together. See [Dire Wolf source](https://github.com/wb2osz/direwolf/tree/a231971a652bfb574a4bae9a5d875fbce53d2267/src).

## Firmware regressions

```sh
.venv-kiss/bin/pio run -e native-macos
.venv-kiss/bin/pio run -e heltec-v3
# Canonical upstream native tests require a working Linux Docker daemon on macOS:
./bin/test-native-docker.sh --quiet
```

`./bin/run-tests.sh` itself rejects Darwin (exit 6); `native-macos` is an upstream build target, not a supported host for the full Linux state-isolation harness. A stalled/unavailable Docker daemon is not a passing test. During automated testing, explicitly select SimRadio or point KISS only at the local virtual medium. `meshtasticd -s` chooses SimRadio and does not exercise KISS integration.

UV-PRO scanning, pairing, receive capture and authorized RF commands are in [HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md). They are manual steps and were not run in this phase.
