import argparse
import asyncio

import pytest
from kiss_stream import Parser
from kiss_test_client import run


async def test_transmit_requires_explicit_authorization():
    args = argparse.Namespace(
        send_frame="not-read-without-authorization", allow_transmit=False
    )
    with pytest.raises(ValueError, match="requires --allow-transmit"):
        await run(args)


async def test_repeated_frames_are_byte_exact(tmp_path):
    received = asyncio.Future()

    async def accept(reader, writer):
        parser, frames = Parser(), []
        while data := await reader.read(7):
            frames.extend(parser.feed(data))
        writer.close()
        await writer.wait_closed()
        received.set_result(frames)

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    fixture = tmp_path / "frame.ax25"
    fixture.write_bytes(bytes(range(256)))
    args = argparse.Namespace(
        send_frame=str(fixture),
        allow_transmit=True,
        host="127.0.0.1",
        port=server.sockets[0].getsockname()[1],
        max_frame=272,
        tnc_port=12,
        repeat=2,
        interval=0,
        count=0,
    )
    try:
        await run(args)
        assert await asyncio.wait_for(received, 1) == [(12, bytes(range(256)))] * 2
    finally:
        server.close()
        await server.wait_closed()
