"""Use real localhost sockets to pin stream semantics, station identity, and medium policy."""

import asyncio
import random

import pytest
from kiss_stream import Parser, encode
from virtual_kiss_medium import Medium


class Client:
    async def connect(self, medium, station):
        self.reader, self.writer = await asyncio.open_connection(
            "127.0.0.1", medium.ports[station]
        )
        self.parser = Parser()
        self.frames = []
        await medium.wait_connected(station)
        return self

    async def send(self, payload, port=0, fragment=False):
        data = encode(payload, port)
        if fragment:
            for byte in data:
                self.writer.write(bytes([byte]))
                await self.writer.drain()
                await asyncio.sleep(0)
        else:
            self.writer.write(data)
            await self.writer.drain()

    async def receive(self, timeout=1):
        async with asyncio.timeout(timeout):
            while not self.frames:
                data = await self.reader.read(13)
                if not data:
                    raise ConnectionError("disconnected")
                self.frames.extend(self.parser.feed(data))
        return self.frames.pop(0)

    async def close(self):
        self.writer.close()
        await self.writer.wait_closed()


@pytest.fixture
async def network():
    medium = await Medium({"A": 0, "B": 0, "C": 0}).start()
    clients = [await Client().connect(medium, station) for station in "ABC"]
    try:
        yield medium, clients
    finally:
        await asyncio.gather(*(client.close() for client in clients))
        await medium.close()
        assert not medium.tasks


async def test_two_way_three_station_no_self(network):
    _, (a, b, c) = network
    binary = bytes(range(256))
    await a.send(binary, port=12, fragment=True)
    assert await b.receive() == (12, binary)
    assert await c.receive() == (12, binary)
    with pytest.raises(TimeoutError):
        await a.receive(0.03)
    await b.send(b"reply")
    assert await a.receive() == (0, b"reply")
    assert await c.receive() == (0, b"reply")


async def test_restricted_topology_does_not_route(network):
    medium, (a, b, c) = network
    medium.links = {("A", "B"), ("B", "A"), ("B", "C"), ("C", "B")}
    await a.send(b"A-B")
    assert await b.receive() == (0, b"A-B")
    with pytest.raises(TimeoutError):
        await c.receive(0.03)
    await c.send(b"C-B")
    assert await b.receive() == (0, b"C-B")
    with pytest.raises(TimeoutError):
        await a.receive(0.03)
    await b.send(b"B-broadcast")
    assert await a.receive() == await c.receive() == (0, b"B-broadcast")


async def test_latency_and_airtime(network):
    medium, (a, b, _) = network
    medium.delay = 0.03
    medium.bitrate = 1200
    started = asyncio.get_running_loop().time()
    await a.send(bytes(16))
    assert await b.receive() == (0, bytes(16))
    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed >= 0.03 + 20 * 8 / 1200 - 0.005
    assert elapsed < 1


async def loss_run(seed):
    medium = await Medium({"A": 0, "B": 0}, seed=seed, loss=0.5, duplicate=0.4).start()
    a, b = [await Client().connect(medium, station) for station in "AB"]
    try:
        for i in range(20):
            await a.send(bytes([i]))
        expected = []
        rng = random.Random(
            seed
        )  # nosec B311 - reproduce the simulator's packet decisions
        for i in range(20):
            lost, copies = rng.random() < 0.5, 1 + (rng.random() < 0.4)
            if not lost:
                expected.extend([(0, bytes([i]))] * copies)
        received = [await b.receive() for _ in expected]
        with pytest.raises(TimeoutError):
            await b.receive(0.03)
        assert received == expected
        return received
    finally:
        await a.close()
        await b.close()
        await medium.close()


async def test_seeded_loss_and_duplicate():
    assert await loss_run(25) == await loss_run(25)
    assert await loss_run(25) != await loss_run(26)


async def test_complete_loss_and_duplicates(network):
    medium, (a, b, _) = network
    medium.loss = 1
    await a.send(b"lost")
    with pytest.raises(TimeoutError):
        await b.receive(0.03)
    medium.loss, medium.duplicate = 0, 1
    await a.send(b"twice")
    assert await b.receive() == await b.receive() == (0, b"twice")


async def test_disconnect_reconnect_drops_partial_frame(network):
    medium, (a, b, _) = network
    a.writer.write(b"\xc0\x00partial\xdb")
    await a.writer.drain()
    await a.close()
    await medium.wait_connected("A", False)
    await b.send(b"not queued for offline A")
    await asyncio.sleep(0.01)
    a2 = await Client().connect(medium, "A")
    try:
        await a2.send(b"after reconnect", fragment=True)
        assert await b.receive() == (0, b"after reconnect")
        with pytest.raises(TimeoutError):
            await a2.receive(0.03)
    finally:
        await a2.close()


async def test_coalesced_malformed_oversized_and_empty_frames(network):
    _, (a, b, _) = network
    bad = b"noise\xc0\x01ignored\xc0\x00bad\xdb\x01tail\xc0" + encode(bytes(273))
    a.writer.write(
        bad + encode(b"one") + b"\xc0\xc0" + encode(b"") + encode(b"two", 15)
    )
    await a.writer.drain()
    assert [await b.receive() for _ in range(3)] == [
        (0, b"one"),
        (0, b""),
        (15, b"two"),
    ]
    with pytest.raises(TimeoutError):
        await b.receive(0.03)


async def test_simultaneous_clients(network):
    _, clients = network
    await asyncio.gather(
        *(
            client.send(bytes([index]), fragment=True)
            for index, client in enumerate(clients)
        )
    )
    for index, client in enumerate(clients):
        received = {await client.receive(), await client.receive()}
        assert received == {(0, bytes([other])) for other in range(3) if other != index}


async def test_duplicate_station_connection_rejected(network):
    medium, (a, b, _) = network
    reader, writer = await asyncio.open_connection("127.0.0.1", medium.ports["A"])
    try:
        assert await asyncio.wait_for(reader.read(1), 1) == b""
        await a.send(b"original survives")
        assert await b.receive() == (0, b"original survives")
    finally:
        writer.close()
        await writer.wait_closed()


async def test_shutdown_and_queue_bound(network):
    medium, (a, _, _) = network
    medium.delay = 60
    for i in range(200):
        medium.transmit("A", 0, bytes([i % 256]))
    assert all(session.queue.qsize() <= 64 for session in medium.sessions.values())
    await medium.close()
    assert await asyncio.wait_for(a.reader.read(1), 1) == b""
    assert not medium.tasks


@pytest.mark.parametrize(
    "options",
    [
        {"loss": 1.1},
        {"duplicate": -1},
        {"delay": -1},
        {"delay": float("nan")},
        {"bitrate": -1},
        {"max_frame": 0},
        {"links": {("A", "Z")}},
    ],
)
def test_invalid_configuration(options):
    with pytest.raises(ValueError):
        Medium({"A": 0}, **options)
