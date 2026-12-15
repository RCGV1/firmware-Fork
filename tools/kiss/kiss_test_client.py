#!/usr/bin/env python3
"""Capture TCP KISS frames or explicitly send a raw AX.25 fixture."""

import argparse
import asyncio
import json
import math
import time
from pathlib import Path

from kiss_stream import Parser, encode


async def run(args):
    if args.send_frame and not args.allow_transmit:
        raise ValueError(
            "sending requires --allow-transmit, including when using a simulator"
        )
    reader, writer = await asyncio.open_connection(args.host, args.port)
    parser = Parser(args.max_frame)
    try:
        if args.send_frame:
            payload = Path(args.send_frame).read_bytes()
            if len(payload) > args.max_frame:
                raise ValueError("fixture exceeds --max-frame")
            for index in range(args.repeat):
                writer.write(encode(payload, args.tnc_port))
                await writer.drain()
                print(
                    json.dumps(
                        {
                            "event": "sent",
                            "index": index,
                            "length": len(payload),
                            "time": time.time(),
                        }
                    ),
                    flush=True,
                )
                if index + 1 < args.repeat and args.interval:
                    await asyncio.sleep(args.interval)
        if args.count == 0:
            return
        count = 0
        async with asyncio.timeout(args.timeout):
            while data := await reader.read(4096):
                for port, payload in parser.feed(data):
                    print(
                        json.dumps(
                            {
                                "event": "received",
                                "port": port,
                                "hex": payload.hex(),
                                "length": len(payload),
                                "time": time.time(),
                            }
                        ),
                        flush=True,
                    )
                    if args.output:
                        Path(args.output).write_bytes(payload)
                    if (
                        args.expect_frame
                        and payload != Path(args.expect_frame).read_bytes()
                    ):
                        raise ValueError("received frame differs from expected bytes")
                    count += 1
                    if count >= args.count:
                        return
            raise ConnectionError("peer disconnected before requested frames arrived")
    finally:
        writer.close()
        await writer.wait_closed()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--tnc-port", type=int, default=0, choices=range(16))
    parser.add_argument("--send-frame", help="raw AX.25 frame file, excluding FCS")
    parser.add_argument("--allow-transmit", action="store_true")
    parser.add_argument("--expect-frame", help="byte-for-byte expected raw AX.25 file")
    parser.add_argument("--output", help="write last received raw AX.25 frame")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument(
        "--repeat", type=int, default=1, help="number of explicitly authorized sends"
    )
    parser.add_argument(
        "--interval", type=float, default=0, help="seconds between sends"
    )
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--max-frame", type=int, default=272)
    args = parser.parse_args()
    if (
        args.count < 0
        or args.repeat < 1
        or not math.isfinite(args.interval)
        or args.interval < 0
        or not math.isfinite(args.timeout)
        or args.timeout <= 0
        or not 1 <= args.max_frame <= 65536
    ):
        parser.error("invalid count, timeout or frame bound")
    try:
        asyncio.run(run(args))
    except (ValueError, TimeoutError, ConnectionError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
