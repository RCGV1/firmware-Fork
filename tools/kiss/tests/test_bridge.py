"""Only mocked radio backends: this suite must never scan, pair, or transmit RF."""

import asyncio

import pytest
from kiss_stream import encode
from uvpro_kiss_bridge import BleBackend, Bridge


class FakeBackend:
    def __init__(self):
        self.disconnected = asyncio.Event()
        self.written = bytearray()
        self.closed = False
        self.writes = asyncio.Event()

    async def open(self, receive):
        self.receive = receive

    async def write(self, data):
        self.written.extend(data)
        self.writes.set()

    async def close(self):
        self.closed = True


async def wait_client(bridge, connected=True):
    async with asyncio.timeout(1):
        while (bridge.writer is not None) != connected:
            await asyncio.sleep(0)


@pytest.mark.parametrize("allowed", [False, True])
async def test_raw_stream_and_transmit_authorization(allowed):
    backend = FakeBackend()
    bridge = await Bridge(backend, allow_transmit=allowed, port=0).start()
    reader, writer = await asyncio.open_connection("127.0.0.1", bridge.port)
    await wait_client(bridge)
    try:
        wire = encode(bytes(range(256)))
        for offset in range(0, len(wire), 7):
            backend.receive(wire[offset : offset + 7])
        assert await asyncio.wait_for(reader.readexactly(len(wire)), 1) == wire
        writer.write(b"\xc0\x05\x01\xc0" + wire)
        await writer.drain()
        if allowed:
            async with asyncio.timeout(1):
                while len(backend.written) < len(wire) + 4:
                    await backend.writes.wait()
                    backend.writes.clear()
            assert backend.written == b"\xc0\x05\x01\xc0" + wire
        else:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(backend.writes.wait(), 0.03)
            assert backend.written == b""
    finally:
        writer.close()
        await writer.wait_closed()
        await bridge.close()
        assert backend.closed
        assert not bridge.tasks


async def test_disconnect_reconnect_and_single_client():
    backend = FakeBackend()
    bridge = await Bridge(backend, port=0).start()
    reader, writer = await asyncio.open_connection("127.0.0.1", bridge.port)
    await wait_client(bridge)
    reader2, writer2 = await asyncio.open_connection("127.0.0.1", bridge.port)
    try:
        assert await asyncio.wait_for(reader2.read(1), 1) == b""
        writer.close()
        await writer.wait_closed()
        await wait_client(bridge, False)
        reader3, writer3 = await asyncio.open_connection("127.0.0.1", bridge.port)
        await wait_client(bridge)
        try:
            backend.receive(b"fragment\xdb")
            assert await asyncio.wait_for(reader3.readexactly(9), 1) == b"fragment\xdb"
            backend.disconnected.set()
            assert await asyncio.wait_for(reader3.read(1), 1) == b""
        finally:
            writer3.close()
            await writer3.wait_closed()
    finally:
        writer2.close()
        await writer2.wait_closed()
        await bridge.close()


async def test_overflow_fails_closed():
    backend = FakeBackend()
    bridge = await Bridge(backend, port=0).start()
    reader, writer = await asyncio.open_connection("127.0.0.1", bridge.port)
    await wait_client(bridge)
    try:
        for _ in range(65):
            backend.receive(b"x")
        assert bridge.queue.qsize() == 64
        assert backend.disconnected.is_set()
    finally:
        writer.close()
        await writer.wait_closed()
        await bridge.close()


async def test_backend_write_failure_closes_session():
    class FailingBackend(FakeBackend):
        async def write(self, data):
            raise Exception("simulated Bluetooth write failure")

    backend = FailingBackend()
    bridge = await Bridge(backend, allow_transmit=True, port=0).start()
    reader, writer = await asyncio.open_connection("127.0.0.1", bridge.port)
    await wait_client(bridge)
    try:
        writer.write(encode(b"never replay"))
        await writer.drain()
        assert await asyncio.wait_for(reader.read(1), 1) == b""
        assert backend.disconnected.is_set()
    finally:
        writer.close()
        await writer.wait_closed()
        await bridge.close()


async def test_ble_fragmented_writes_use_response():
    class Characteristic:
        properties = ["write"]

    class FakeClient:
        def __init__(self):
            self.writes = []

        async def write_gatt_char(self, char, data, *, response):
            assert char is characteristic
            assert response is True
            self.writes.append(data)

    characteristic = Characteristic()
    backend = BleBackend("explicit-test-uuid", write_size=20)
    backend.client = FakeClient()
    backend.write_char = characteristic
    data = encode(bytes(range(256)))
    await backend.write(data)
    assert b"".join(backend.client.writes) == data
    assert max(map(len, backend.client.writes)) <= 20
    characteristic.properties = ["write-without-response"]
    with pytest.raises(RuntimeError):
        await backend.write(data)


@pytest.mark.parametrize("known", [False, True])
async def test_macos_known_peripheral_does_not_require_advertising(monkeypatch, known):
    import sys
    from types import SimpleNamespace

    import uvpro_kiss_bridge as bridge_module

    identifier = "01234567-89AB-CDEF-0123-456789ABCDEF"
    peripheral = SimpleNamespace(name=lambda: "UV-PRO")
    ready = False

    class Manager:
        def __init__(self):
            self.central_manager = self

        async def wait_until_ready(self):
            nonlocal ready
            ready = True

        def retrievePeripheralsWithIdentifiers_(self, identifiers):
            assert ready
            assert identifiers == [identifier]
            return [peripheral] if known else []

    uuid = SimpleNamespace(initWithUUIDString_=lambda value: value)
    monkeypatch.setattr(bridge_module, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(
        sys.modules,
        "Foundation",
        SimpleNamespace(NSUUID=SimpleNamespace(alloc=lambda: uuid)),
    )
    monkeypatch.setitem(
        sys.modules,
        "bleak.backends.corebluetooth.CentralManagerDelegate",
        SimpleNamespace(CentralManagerDelegate=Manager),
    )
    result = await bridge_module.resolve_ble_device(identifier)
    if known:
        assert result.address == identifier
        assert result.name == "UV-PRO"
        assert result.details[0] is peripheral
        assert isinstance(result.details[1], Manager)
    else:
        assert result == identifier


async def test_other_platforms_keep_ble_address(monkeypatch):
    from types import SimpleNamespace

    import uvpro_kiss_bridge as bridge_module

    monkeypatch.setattr(bridge_module, "sys", SimpleNamespace(platform="linux"))
    assert (
        await bridge_module.resolve_ble_device("12:34:56:78:9A:BC")
        == "12:34:56:78:9A:BC"
    )
