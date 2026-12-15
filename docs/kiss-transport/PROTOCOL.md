# Wire profile and codec contracts

## AX.25

The initial connectionless profile uses two 7-byte addresses, control `03` (UI, P/F clear), PID `F0`, and 0-256 information bytes. Header overhead is **16 bytes**. No FCS or HDLC flags appear in the host frame. The source and destination are independently configurable; `MESH-0` is only the initial experimental destination, not embedded in the codec.

`Address` accepts 1-6 uppercase ASCII letters/digits and SSID 0-15. `parseAddress()` accepts optional `-SSID`. Short callsigns are padded with spaces; all six address characters are shifted left one bit. Reserved SSID bits are `11`; the destination extension bit is zero and source extension bit is one. Transmitted frames are commands: destination C=1, source C=0. The example below is a test identity, not a station configuration:

```text
N0CALL-15 -> MESH-0, information 00 C0 DB FF
9A 8A A6 90 40 40 E0  9C 60 86 82 98 98 7F  03 F0  00 C0 DB FF
```

`Ax25UiCodec::encode()` writes into caller storage, returns `written=0` on failure, and validates the entire request before writing. A null information pointer is valid only for length zero. Input/output buffers must not overlap. `decode()` returns a borrowed `FrameView` and clears it on failure. Payload bytes may contain every byte value, including NUL. No text conversion is performed.

The receive profile deliberately rejects lowercase/non-alphanumeric characters, non-trailing padding, nonzero character low bits, reserved SSID bits other than `11`, legacy equal C bits, digipeater/extended-address lists, other control bytes (including UI with P/F set), and other PIDs. Both valid v2 command and response C-bit pairs are decoded; `FrameView.command` distinguishes them. The codec sends no response and implements no link state. Future destination filtering belongs above the codec.

**256 is the standard default N1 adopted by this phase, not an absolute AX.25 theoretical limit or a verified UV-PRO maximum.** There is no XID negotiation, segmentation, or fragmentation. Dire Wolf supports larger frames, but no broader interoperable hardware limit has been established here. The complete current Meshtastic radio frame is at most 255 bytes and fits without reducing its existing payload budget. Reject information above 256 rather than silently truncating it; a real TNC with a smaller measured limit must impose an additional connection/backend limit.

This profile follows [AX.25 v2.2 sections 3.5, 3.12, 4.3.3 and 6.1](https://www.ax25.net/AX25.2.2-Jul%2098-2.pdf). Independent validation uses [Dire Wolf's AX.25 constructors](https://github.com/wb2osz/direwolf/blob/a231971a652bfb574a4bae9a5d875fbce53d2267/src/ax25_pad2.c). APRS's common equal C-bit practice is not the v2.2 command encoding used here.

## KISS

`KissCodec` handles arbitrary bytes without AX.25 knowledge. The type byte has port 0-15 in the high nibble and command 0 (data) in the low nibble. **The type byte is escaped too**: port 12 produces type `C0`, encoded `DB DC`. There is no checksum at this layer.

| Byte      | Encoding inside a frame |
| --------- | ----------------------- |
| FEND `C0` | `DB DC`                 |
| FESC `DB` | `DB DD`                 |
| Other     | Unchanged               |

Frames start and end with `C0`. Adjacent delimiters are ignored. `C0 00 C0` is a valid data frame with an empty payload; `C0 C0` is not a data frame. Noise before the first delimiter is ignored. Calls to `KissParser::feed(byte)` retain all state across arbitrary read boundaries; feed every byte, even after reporting an error.

```mermaid
stateDiagram-v2
    [*] --> Seeking
    Seeking --> Collecting: FEND
    Collecting --> Escaped: FESC
    Escaped --> Collecting: TFEND / TFESC, append decoded byte
    Escaped --> Discarding: other byte, MalformedEscape
    Collecting --> Discarding: buffer full, Oversized
    Collecting --> Discarding: non-data command, UnsupportedCommand
    Discarding --> Collecting: FEND, reset frame
    Escaped --> Collecting: FEND, MalformedEscape and reset
    Collecting --> Collecting: FEND, emit only if type present
```

The parser accepts all data ports, exposes the decoded port, and leaves supported-port filtering to its caller. Its capacity excludes the type byte. Storage may be sized for 272 AX.25 bytes or any other application bound; KISS itself has no AX.25 size constant. An empty null/zero-capacity storage parser can receive a type-only frame. `Frame` data/port/length must be consumed immediately; later `feed()` calls may overwrite storage and metadata. `reset()` returns to seeking a fresh delimiter.

Only data commands are implemented. TX delay, persistence, slot time, TX tail, duplex, hardware commands, XKISS and return-to-command-mode are unsupported. These are reported once, then discarded through the next delimiter. The host bridge preserves raw bytes (including commands) only after explicit transmit authorization; it does not configure these settings itself.

Intentional robustness policy: [the original KISS description](https://www.ax25.net/kiss.aspx) continues frame assembly after invalid escape input. This implementation drops the damaged frame to avoid delivering corrupted Meshtastic bytes. Oversized frames likewise drop without further writes. Every delimiter restores frame collection, including a delimiter after a dangling escape. No timeout or operating-system API exists inside the parser.

Worst-case output storage for N data bytes is `2*N + 4` (two delimiters plus an escaped type). `encode()` calculates the exact bound before writing and checks arithmetic against caller capacity, including enormous length arguments. No heap allocation, inheritance, exceptions, Bluetooth dependency or firmware header dependency is needed.

```mermaid
flowchart LR
    M[Compact Meshtastic frame: up to 255 bytes] --> A[AX.25: 16-byte header + information]
    A --> K[KISS: type + escaped bytes + delimiters]
    K --> S[Arbitrary stream chunks]
    S --> T[TNC: HDLC/FCS/bit stuffing]
    T --> R[RF modulation]
```
