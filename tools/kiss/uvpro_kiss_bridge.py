#!/usr/bin/env python3
"""Experimental localhost KISS byte bridge; receive-only unless --allow-transmit is set."""

import argparse
import asyncio
import logging
import signal
import sys

from kiss_stream import Parser

SERVICE = "00000001-ba2a-46c9-ae49-01b0961f68bb"
WRITE = "00000002-ba2a-46c9-ae49-01b0961f68bb"
NOTIFY = "00000003-ba2a-46c9-ae49-01b0961f68bb"
LOG = logging.getLogger("kiss.bridge")


async def resolve_ble_device(identifier):
    if sys.platform != "darwin":
        return identifier

    from bleak.backends.corebluetooth.CentralManagerDelegate import (
        CentralManagerDelegate,
    )
    from bleak.backends.device import BLEDevice
    from Foundation import NSUUID

    uuid = NSUUID.alloc().initWithUUIDString_(identifier)
    if uuid is None:
        return identifier
    manager = CentralManagerDelegate()
    await manager.wait_until_ready()
    peripherals = manager.central_manager.retrievePeripheralsWithIdentifiers_([uuid])
    if not peripherals:
        return identifier
    peripheral = peripherals[0]
    LOG.info("using known macOS BLE peripheral %s (%s)", peripheral.name(), identifier)
    return BLEDevice(identifier, peripheral.name(), (peripheral, manager))


class BleBackend:
    def __init__(self, device, write_size=20):
        self.device, self.write_size = device, write_size
        self.disconnected = asyncio.Event()
        self.client = None

    async def open(self, receive):
        from bleak import BleakClient

        self.client = BleakClient(
            await resolve_ble_device(self.device),
            disconnected_callback=lambda _: self.disconnected.set(),
        )
        await self.client.connect()
        service = self.client.services.get_service(SERVICE)
        if service is None:
            raise RuntimeError(
                "BLE KISS service absent; do not substitute Benshi control UUIDs"
            )
        self.write_char = service.get_characteristic(WRITE)
        notify_char = service.get_characteristic(NOTIFY)
        if (
            notify_char is None
            or self.write_char is None
            or "notify" not in notify_char.properties
        ):
            raise RuntimeError(
                "BLE KISS characteristics missing or notifications unavailable"
            )
        LOG.info(
            "BLE characteristics: TX=%s RX=%s; RF transmit capability remains unverified",
            self.write_char.properties,
            notify_char.properties,
        )
        await self.client.start_notify(
            notify_char, lambda _, data: receive(bytes(data))
        )

    async def write(self, data):
        if "write" not in self.write_char.properties:
            raise RuntimeError(
                "KISS characteristic does not support write-with-response"
            )
        for offset in range(0, len(data), self.write_size):
            await asyncio.wait_for(
                self.client.write_gatt_char(
                    self.write_char,
                    data[offset : offset + self.write_size],
                    response=True,
                ),
                5,
            )

    async def close(self):
        if self.client and self.client.is_connected:
            await self.client.disconnect()


class SerialBackend:
    """Use an OS-provided SPP serial device; no BlueZ or guessed RFCOMM channel."""

    def __init__(self, path, baud=115200):
        self.path, self.baud = path, baud
        self.disconnected = asyncio.Event()
        self.serial = None
        self.task = None

    async def open(self, receive):
        import serial

        self.serial = serial.Serial(self.path, self.baud, timeout=0.2, write_timeout=2)

        async def pump():
            try:
                while True:
                    data = await asyncio.to_thread(self.serial.read, 4096)
                    if data:
                        receive(data)
            except asyncio.CancelledError:
                raise
            except (OSError, serial.SerialException) as error:
                LOG.error("serial connection lost: %s", error)
                self.disconnected.set()

        self.task = asyncio.create_task(pump())

    async def write(self, data):
        offset = 0
        while offset < len(data):
            count = await asyncio.to_thread(self.serial.write, data[offset:])
            if not count:
                raise ConnectionError("serial write made no progress")
            offset += count

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.serial:
            await asyncio.to_thread(self.serial.close)


class Bridge:
    def __init__(self, backend, *, allow_transmit=False, host="127.0.0.1", port=8001):
        self.backend, self.allow_transmit = backend, allow_transmit
        self.host, self.port = host, port
        self.server = None
        self.writer = None
        self.queue = asyncio.Queue(maxsize=64)
        self.tasks = set()
        self.closing = False
        self.rx_parser, self.tx_parser = Parser(4096), Parser(4096)

    def receive(self, data):
        self.log_frames("RX", self.rx_parser, data)
        if self.writer is not None:
            try:
                self.queue.put_nowait(data)
            except asyncio.QueueFull:
                LOG.error(
                    "RX queue overflow; closing connection to avoid a corrupted stream"
                )
                self.backend.disconnected.set()

    @staticmethod
    def log_frames(direction, parser, data):
        LOG.debug("%s bytes %s", direction, data.hex())
        for port, payload in parser.feed(data):
            LOG.info(
                "%s KISS port=%d length=%d hex=%s",
                direction,
                port,
                len(payload),
                payload.hex(),
            )

    async def start(self):
        await self.backend.open(self.receive)
        self.server = await asyncio.start_server(
            self._accept, self.host, self.port, limit=8192
        )
        self.port = self.server.sockets[0].getsockname()[1]
        LOG.info(
            "connected; localhost endpoint %s:%d; transmit %s",
            self.host,
            self.port,
            "AUTHORIZED" if self.allow_transmit else "DISABLED",
        )
        return self

    async def _accept(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        workers = []
        try:
            if (
                self.closing
                or self.writer is not None
                or self.backend.disconnected.is_set()
            ):
                return
            self.writer = writer
            self.tx_parser.reset()
            self.rx_parser.reset()
            LOG.info("TCP client connected")

            async def tcp_to_radio():
                while data := await reader.read(4096):
                    if self.allow_transmit:
                        self.log_frames("TX", self.tx_parser, data)
                        await self.backend.write(data)
                    else:
                        LOG.warning(
                            "receive-only: discarded %d client bytes", len(data)
                        )

            async def radio_to_tcp():
                while True:
                    data = await self.queue.get()
                    writer.write(data)
                    await asyncio.wait_for(writer.drain(), 2)

            workers = [
                asyncio.create_task(tcp_to_radio()),
                asyncio.create_task(radio_to_tcp()),
                asyncio.create_task(self.backend.disconnected.wait()),
            ]
            done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
            for worker in done:
                worker.result()
        except Exception as error:
            LOG.error("bridge session ended: %s", error)
            self.backend.disconnected.set()
        finally:
            for worker in workers:
                worker.cancel()
            writer.close()
            if self.writer is writer:
                self.writer = None
                while not self.queue.empty():
                    self.queue.get_nowait()
            await asyncio.gather(*workers, return_exceptions=True)
            try:
                await writer.wait_closed()
            except OSError:
                pass
            self.tasks.discard(task)

    async def close(self):
        self.closing = True
        if self.server:
            self.server.close()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        if self.server:
            await self.server.wait_closed()
        await self.backend.close()


async def run(args):
    if args.scan:
        from bleak import BleakScanner

        for device, advertisement in (
            await BleakScanner.discover(timeout=8, return_adv=True)
        ).values():
            print(device.address, device.name, advertisement.service_uuids)
        return
    if not args.device and not args.serial:
        raise ValueError(
            "select --device macOS-UUID or --serial /dev/cu.DEVICE, or use --scan"
        )
    backend = (
        SerialBackend(args.serial)
        if args.serial
        else BleBackend(args.device, args.write_size)
    )
    bridge = Bridge(
        backend, allow_transmit=args.allow_transmit, host=args.host, port=args.port
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    waits = []
    try:
        await bridge.start()
        waits = [
            asyncio.create_task(stop.wait()),
            asyncio.create_task(backend.disconnected.wait()),
        ]
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        if backend.disconnected.is_set():
            LOG.warning(
                "radio disconnected; exiting, reconnect by restarting this command"
            )
    finally:
        for task in waits:
            task.cancel()
        await asyncio.gather(*waits, return_exceptions=True)
        await bridge.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--device", help="explicit BLE device UUID on macOS")
    selection.add_argument(
        "--serial", help="explicit OS-created Bluetooth SPP serial path"
    )
    selection.add_argument("--scan", action="store_true")
    parser.add_argument(
        "--write-size", type=int, default=20, choices=range(1, 513), metavar="1-512"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--allow-transmit",
        action="store_true",
        help="explicitly authorize forwarding client bytes to RF hardware",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)
    try:
        asyncio.run(run(args))
    except (ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
