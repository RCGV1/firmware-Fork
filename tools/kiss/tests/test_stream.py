import random

import pytest
from kiss_stream import Parser, encode


@pytest.mark.parametrize("port", range(16))
def test_all_bytes_every_split(port):
    payload = bytes(range(256))
    wire = encode(payload, port)
    for split in range(len(wire) + 1):
        parser = Parser(256)
        assert list(parser.feed(wire[:split])) + list(parser.feed(wire[split:])) == [
            (port, payload)
        ]


def test_noise_malformed_and_recovery():
    parser = Parser(2)
    data = b"junk\xc0\x01x\xc0\x00\xdb\x01\xc0" + encode(b"123") + encode(b"\xc0\xdb")
    assert list(parser.feed(data)) == [(0, b"\xc0\xdb")]
    assert parser.errors == {"command": 1, "escape": 1, "oversize": 1}
    assert list(parser.feed(b"\xc0\xc0" + encode(b""))) == [(0, b"")]


def test_random_stream_memory_bound():
    parser = Parser(32)
    random_bytes = random.Random(0).randbytes(100000)  # nosec B311: test data
    for offset in range(0, len(random_bytes), 19):
        for _, payload in parser.feed(random_bytes[offset : offset + 19]):
            assert len(payload) <= 32
        assert len(parser.buffer) <= 32
    assert list(parser.feed(encode(b"recovered"))) == [(0, b"recovered")]
