"""Bounded data-only KISS framing for host tooling; no AX.25 interpretation."""

from collections import Counter

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD


def encode(payload: bytes, port: int = 0) -> bytes:
    if not 0 <= port <= 15:
        raise ValueError("KISS port must be 0-15")
    raw = bytes([port << 4]) + payload
    return (
        bytes([FEND])
        + raw.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc")
        + bytes([FEND])
    )


class Parser:
    def __init__(self, capacity: int = 272):
        if capacity < 0:
            raise ValueError("negative capacity")
        self.capacity = capacity
        self.errors: Counter[str] = Counter()
        self.reset()

    def reset(self):
        self.state = "seeking"
        self.buffer = bytearray()
        self.port = None

    def feed(self, data: bytes):
        """Yield (port, payload); invalid frames are dropped until the next FEND."""
        for byte in data:
            if byte == FEND:
                frame = None
                if self.state == "collecting" and self.port is not None:
                    frame = self.port, bytes(self.buffer)
                elif self.state == "escaped":
                    self.errors["escape"] += 1
                self.state = "collecting"
                self.buffer.clear()
                self.port = None
                if frame is not None:
                    yield frame
                continue
            if self.state in ("seeking", "discarding"):
                continue
            if self.state == "escaped":
                if byte not in (TFEND, TFESC):
                    self.errors["escape"] += 1
                    self.state = "discarding"
                    continue
                byte = FEND if byte == TFEND else FESC
                self.state = "collecting"
            elif byte == FESC:
                self.state = "escaped"
                continue
            if self.port is None:
                if byte & 15:
                    self.errors["command"] += 1
                    self.state = "discarding"
                else:
                    self.port = byte >> 4
            elif len(self.buffer) == self.capacity:
                self.errors["oversize"] += 1
                self.state = "discarding"
            else:
                self.buffer.append(byte)
