#!/usr/bin/env python3
"""Packet-level shared medium. Each station has its own localhost TCP KISS endpoint."""

import argparse
import asyncio
import json
import logging
import math
import random
import signal
from dataclasses import dataclass, field

from kiss_stream import Parser, encode

LOG = logging.getLogger("kiss.medium")


@dataclass(eq=False)
class Session:
    station: str
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=64))


class Medium:
    def __init__(
        self,
        stations: dict[str, int],
        *,
        host="127.0.0.1",
        links=None,
        delay=0.0,
        loss=0.0,
        duplicate=0.0,
        seed=0,
        bitrate=0,
        echo=False,
        max_frame=272,
    ):
        if (
            not stations
            or any(not name for name in stations)
            or any(not 0 <= port <= 65535 for port in stations.values())
        ):
            raise ValueError("stations require names and TCP ports 0-65535")
        if (
            not all(math.isfinite(x) for x in (delay, loss, duplicate, bitrate))
            or delay < 0
            or bitrate < 0
        ):
            raise ValueError("delay/bitrate must be finite and nonnegative")
        if not 0 <= loss <= 1 or not 0 <= duplicate <= 1 or not 1 <= max_frame <= 65536:
            raise ValueError("invalid loss, duplicate probability, or frame bound")
        if links is not None and any(
            a not in stations or b not in stations for a, b in links
        ):
            raise ValueError("topology names an unknown station")
        self.ports = dict(stations)
        self.host, self.links = host, links
        self.delay, self.loss, self.duplicate = delay, loss, duplicate
        self.bitrate, self.echo, self.max_frame = bitrate, echo, max_frame
        self.random = random.Random(seed)  # nosec B311: deterministic simulation
        self.servers = []
        self.sessions: dict[str, Session] = {}
        self.tasks = set()
        self.events = asyncio.Condition()
        self.closing = False

    async def start(self):
        try:
            for name, port in self.ports.items():

                async def accept(reader, writer, station=name):
                    await self._accept(station, reader, writer)

                server = await asyncio.start_server(accept, self.host, port, limit=8192)
                self.servers.append(server)
                self.ports[name] = server.sockets[0].getsockname()[1]
                LOG.info(
                    json.dumps(
                        {
                            "event": "listen",
                            "station": name,
                            "host": self.host,
                            "port": self.ports[name],
                        }
                    )
                )
        except BaseException:
            await self.close()
            raise
        return self

    async def wait_connected(self, station, connected=True):
        async with self.events:
            await asyncio.wait_for(
                self.events.wait_for(lambda: (station in self.sessions) == connected), 3
            )

    async def _accept(self, station, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        session = Session(station, reader, writer)
        workers = []
        try:
            if self.closing or station in self.sessions:
                return  # one connection per named station; never silently merge station identities
            self.sessions[station] = session
            async with self.events:
                self.events.notify_all()
            LOG.info(json.dumps({"event": "connected", "station": station}))
            workers = [
                asyncio.create_task(self._receive(session)),
                asyncio.create_task(self._deliver(session)),
            ]
            done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for worker in done:
                worker.result()
        except (ConnectionError, OSError, asyncio.TimeoutError) as error:
            LOG.info("station %s disconnected: %s", station, error)
        finally:
            for worker in workers:
                worker.cancel()
            writer.close()
            if self.sessions.get(station) is session:
                del self.sessions[station]
                async with self.events:
                    self.events.notify_all()
            await asyncio.gather(*workers, return_exceptions=True)
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass
            self.tasks.discard(task)

    async def _receive(self, session):
        parser = Parser(self.max_frame)
        while data := await session.reader.read(4096):
            previous_errors = sum(parser.errors.values())
            for port, payload in parser.feed(data):
                self.transmit(session.station, port, payload)
            if sum(parser.errors.values()) != previous_errors:
                LOG.info(
                    json.dumps(
                        {
                            "event": "malformed",
                            "station": session.station,
                            "errors": dict(parser.errors),
                        }
                    )
                )

    def transmit(self, source, port, payload):
        LOG.info(
            json.dumps(
                {
                    "event": "tx",
                    "source": source,
                    "port": port,
                    "length": len(payload),
                    "hex": payload.hex(),
                }
            )
        )
        airtime = 8 * (len(payload) + 4) / self.bitrate if self.bitrate else 0
        due = asyncio.get_running_loop().time() + self.delay + airtime
        for destination, session in sorted(self.sessions.items()):
            if destination == source and not self.echo:
                continue
            if self.links is not None and (source, destination) not in self.links:
                continue
            lost = self.random.random() < self.loss
            copies = 1 + (self.random.random() < self.duplicate)
            LOG.info(
                json.dumps(
                    {
                        "event": "route",
                        "source": source,
                        "destination": destination,
                        "lost": lost,
                        "copies": 0 if lost else copies,
                    }
                )
            )
            if lost:
                continue
            for _ in range(copies):
                try:
                    session.queue.put_nowait((due, encode(payload, port)))
                except asyncio.QueueFull:
                    LOG.warning("queue full: drop %s -> %s", source, destination)

    async def _deliver(self, session):
        while True:
            due, data = await session.queue.get()
            await asyncio.sleep(max(0, due - asyncio.get_running_loop().time()))
            session.writer.write(data)
            await asyncio.wait_for(session.writer.drain(), 2)
            LOG.info(
                json.dumps(
                    {
                        "event": "rx",
                        "destination": session.station,
                        "kiss_hex": data.hex(),
                    }
                )
            )

    async def close(self):
        self.closing = True
        for server in self.servers:
            server.close()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        await asyncio.gather(*(server.wait_closed() for server in self.servers))
        self.servers.clear()


async def run(args):
    stations = {}
    for value in args.station:
        name, port = value.rsplit(":", 1)
        if name in stations:
            raise ValueError("duplicate station name")
        stations[name] = int(port)
    links = None
    if args.link is not None:
        links = set()
        for value in args.link:
            a, b = value.split(":")
            links.update(((a, b), (b, a)))
    medium = Medium(
        stations,
        host=args.host,
        links=links,
        delay=args.delay,
        loss=args.loss,
        duplicate=args.duplicate,
        seed=args.seed,
        bitrate=args.bitrate,
        echo=args.echo,
        max_frame=args.max_frame,
    )
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopped.set)
    try:
        await medium.start()
        await stopped.wait()
    finally:
        await medium.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--station", action="append", required=True, metavar="NAME:PORT"
    )
    parser.add_argument(
        "--link",
        action="append",
        help="bidirectional NAME:NAME; omit for full connectivity",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--delay", type=float, default=0)
    parser.add_argument("--loss", type=float, default=0)
    parser.add_argument("--duplicate", type=float, default=0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--bitrate",
        type=float,
        default=0,
        help="optional approximate airtime, bits/sec",
    )
    parser.add_argument("--max-frame", type=int, default=272)
    parser.add_argument("--echo", action="store_true")
    parser.add_argument("--log", help="JSON packet log file (otherwise stderr)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, filename=args.log, format="%(message)s")
    try:
        asyncio.run(run(args))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
