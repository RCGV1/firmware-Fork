#!/usr/bin/env python3
"""Exercise real native KISS nodes through the existing TCP client API, entirely on localhost."""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import socket
import struct
import subprocess
import uuid
from pathlib import Path

from meshtastic.protobuf import channel_pb2, mesh_pb2, portnums_pb2
from meshtastic.tcp_interface import TCPInterface
from pubsub import pub
from virtual_kiss_medium import Medium


class RecordedMedium(Medium):
    def __init__(self, stations, **options):
        super().__init__(stations, **options)
        self.frames = []

    def transmit(self, source, port, payload):
        if len(payload) >= 32:
            to_node, from_node, packet_id = struct.unpack_from("<III", payload, 16)
            self.frames.append(
                dict(
                    station=source,
                    to=to_node,
                    sender=from_node,
                    id=packet_id,
                    length=len(payload),
                    hex=payload.hex(),
                )
            )
        super().transmit(source, port, payload)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


async def wait_for(predicate, description, timeout=60):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.1)
    print(f"PASS {description}", flush=True)


async def validate(binary, output):
    output.mkdir(parents=True, exist_ok=False)
    logging.basicConfig(filename=output / "medium.log", level=logging.INFO)
    medium = RecordedMedium(
        {name: 0 for name in "ABC"},
        links={("A", "B"), ("B", "A"), ("B", "C"), ("C", "B")},
        delay=0.02,
    )
    await medium.start()
    processes, log_files, interfaces, events, checks = {}, [], {}, [], []
    loop = asyncio.get_running_loop()

    def received(packet, interface):
        name = next(
            (key for key, value in interfaces.items() if value is interface), None
        )
        if name:
            loop.call_soon_threadsafe(events.append, (name, packet))

    pub.subscribe(received, "meshtastic.receive")

    async def check(predicate, description, timeout=60):
        await wait_for(predicate, description, timeout)
        checks.append(description)

    def delivered(name, packet_id, payload):
        return any(
            station == name
            and packet.get("id") == packet_id
            and packet.get("decoded", {}).get("payload") == payload
            for station, packet in events
        )

    def acknowledged(name, packet_id, remote):
        return any(
            station == name
            and packet.get("from") == remote
            and packet.get("decoded", {}).get("requestId") == packet_id
            and "routing" in packet["decoded"]
            and packet["decoded"]["routing"].get("errorReason", "NONE") == "NONE"
            for station, packet in events
        )

    async def send(
        source, destination, payload, *, ack=True, port=portnums_pb2.PRIVATE_APP
    ):
        return await asyncio.to_thread(
            interfaces[source].sendData,
            payload,
            destinationId=interfaces[destination].myInfo.my_node_num,
            portNum=port,
            wantAck=ack,
            channelIndex=1,
            hopLimit=3,
        )

    result = {"binary": str(binary), "checks": checks}
    try:
        api_ports = {name: free_port() for name in "ABC"}
        for index, name in enumerate("ABC", 1):
            directory = output / name
            directory.mkdir()
            config = {
                "Lora": {
                    "Module": "kiss",
                    "KISS": {
                        "Address": "127.0.0.1",
                        "TcpPort": medium.ports[name],
                        "Source": f"N0CALL-{index}",
                        "Destination": "MESH",
                    },
                },
                "General": {
                    "MACAddress": f"02:00:00:00:01:{index:02x}",
                    "ConfigDirectory": "",
                    "AvailableDirectory": "",
                },
                "Logging": {"LogLevel": "debug", "AsciiLogs": True},
            }
            config_path = directory / "config.yaml"
            config_path.write_text(json.dumps(config, indent=2) + "\n")
            log = (directory / "daemon.log").open("wb")
            log_files.append(log)
            environment = dict(os.environ, HOME=str(directory))
            processes[name] = subprocess.Popen(
                [
                    str(binary),
                    "-c",
                    str(config_path),
                    "-p",
                    str(api_ports[name]),
                    "-d",
                    str(directory / "vfs"),
                ],
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        await check(
            lambda: set(medium.sessions) == set("ABC"),
            "three native KISS connections",
            30,
        )
        for name in "ABC":
            interfaces[name] = await asyncio.to_thread(
                TCPInterface, "127.0.0.1", portNumber=api_ports[name], timeout=20
            )
            channel = interfaces[name].localNode.channels[1]
            channel.role = channel_pb2.Channel.SECONDARY
            channel.settings.name = "kiss-test"
            channel.settings.psk = hashlib.sha256(
                b"offline KISS integration test"
            ).digest()
            await asyncio.to_thread(interfaces[name].localNode.writeChannel, 1)
        await asyncio.sleep(2)
        result["nodes"] = {
            name: value.myInfo.my_node_num for name, value in interfaces.items()
        }
        assert len(set(result["nodes"].values())) == 3

        for interface in interfaces.values():
            heartbeat = mesh_pb2.ToRadio()
            heartbeat.heartbeat.nonce = 1
            await asyncio.to_thread(interface._sendToRadio, heartbeat)
        await check(
            lambda: all(
                any(
                    node.get("num") == remote.myInfo.my_node_num
                    and node.get("user", {}).get("publicKey")
                    for node in interface.nodes.values()
                )
                for name, interface in interfaces.items()
                for peer, remote in interfaces.items()
                if peer != name
            ),
            "NodeInfo public keys propagate across A-B-C",
            90,
        )
        for source, destination in [("A", "B"), ("A", "C")]:
            payload = f"KISS PKI {source}-{destination} {uuid.uuid4()}".encode()
            packet = await asyncio.to_thread(
                interfaces[source].sendText,
                payload.decode(),
                destinationId=result["nodes"][destination],
                wantAck=True,
                channelIndex=0,
                hopLimit=3,
            )
            await check(
                lambda dest=destination, pid=packet.id, data=payload: delivered(
                    dest, pid, data
                ),
                f"{source}-{destination} PKI text delivery",
            )
            await check(
                lambda src=source, pid=packet.id, dest=destination: acknowledged(
                    src, pid, result["nodes"][dest]
                ),
                f"{source}-{destination} PKI remote ACK",
            )
            assert any(
                station == destination
                and p.get("id") == packet.id
                and p.get("pkiEncrypted")
                for station, p in events
            )
            await asyncio.sleep(2.1)  # Respect the client API text-message rate limit.

        payload = f"KISS broadcast {uuid.uuid4()}".encode()
        broadcast = await asyncio.to_thread(
            interfaces["A"].sendText, payload.decode(), channelIndex=1, hopLimit=3
        )
        await check(
            lambda: delivered("B", broadcast.id, payload)
            and delivered("C", broadcast.id, payload),
            "text broadcast delivered over A-B-C",
        )

        for source, destination in [("A", "B"), ("B", "A"), ("B", "C")]:
            payload = f"KISS {source} to {destination} {uuid.uuid4()}".encode()
            packet = await send(source, destination, payload)
            await check(
                lambda dest=destination, pid=packet.id, data=payload: delivered(
                    dest, pid, data
                ),
                f"{source}-{destination} application delivery",
            )
            await check(
                lambda src=source, pid=packet.id, dest=destination: acknowledged(
                    src, pid, result["nodes"][dest]
                ),
                f"{source}-{destination} remote ACK",
            )
            assert all(
                payload.hex() not in frame["hex"]
                for frame in medium.frames
                if frame["id"] == packet.id
            )

        payload = f"KISS A via B to C {uuid.uuid4()}".encode()
        packet = await send("A", "C", payload)
        await check(
            lambda: delivered("C", packet.id, payload),
            "A-B-C routed application delivery",
        )
        await check(
            lambda: acknowledged("A", packet.id, result["nodes"]["C"]),
            "A-B-C routed remote ACK",
        )
        assert any(
            frame["station"] == "B" and frame["id"] == packet.id
            for frame in medium.frames
        )

        medium.loss = 1.0
        payload = f"KISS retry {uuid.uuid4()}".encode()
        packet = await send("A", "C", payload)
        await check(
            lambda: sum(
                frame["station"] == "A" and frame["id"] == packet.id
                for frame in medium.frames
            )
            >= 2,
            "Router retransmits after loss",
            90,
        )
        medium.loss = 0.0
        await check(
            lambda: delivered("C", packet.id, payload),
            "delivery after loss recovery",
            90,
        )
        await check(
            lambda: acknowledged("A", packet.id, result["nodes"]["C"]),
            "remote ACK after loss recovery",
        )

        medium.duplicate = 1.0
        payload = f"KISS duplicate {uuid.uuid4()}".encode()
        packet = await send("A", "C", payload)
        await check(
            lambda: delivered("C", packet.id, payload),
            "delivery with duplicate medium frames",
        )
        await check(
            lambda: acknowledged("A", packet.id, result["nodes"]["C"]),
            "remote ACK with duplicates",
        )
        await asyncio.sleep(3)
        assert (
            sum(
                station == "C"
                and p.get("id") == packet.id
                and p.get("decoded", {}).get("payload") == payload
                for station, p in events
            )
            == 1
        )
        medium.duplicate = 0.0
        checks.append("duplicate suppression at the receiving application")

        medium.loss = 1.0
        payload = f"KISS pending across reconnect {uuid.uuid4()}".encode()
        packet = await send("A", "C", payload)
        await check(
            lambda: any(
                frame["station"] == "A" and frame["id"] == packet.id
                for frame in medium.frames
            ),
            "packet is awaiting ACK before connection loss",
        )
        for session in tuple(medium.sessions.values()):
            session.writer.close()
        await check(lambda: not medium.sessions, "KISS connection loss detected", 5)
        await check(
            lambda: set(medium.sessions) == set("ABC"),
            "all KISS connections re-established",
            20,
        )
        medium.loss = 0.0
        await check(
            lambda: delivered("C", packet.id, payload),
            "in-flight routed delivery recovered after reconnect",
            90,
        )
        await check(
            lambda: acknowledged("A", packet.id, result["nodes"]["C"]),
            "in-flight remote ACK recovered after reconnect",
        )

        data = mesh_pb2.Data(portnum=portnums_pb2.PRIVATE_APP, bitfield=0)
        length = 0
        while True:
            data.payload = bytes(i % 256 for i in range(length + 1))
            # Reserve the PKI CCM tag (8 bytes) and extra nonce (4 bytes).
            if data.ByteSize() > 239 - 12:
                break
            length += 1
        payload = bytes(i % 256 for i in range(length))
        packet = await send("A", "C", payload, port=portnums_pb2.PRIVATE_APP)
        await check(
            lambda: delivered("C", packet.id, payload),
            "maximum compact frame binary delivery",
        )
        await check(
            lambda: acknowledged("A", packet.id, result["nodes"]["C"]),
            "maximum compact frame remote ACK",
        )
        frames = [frame for frame in medium.frames if frame["id"] == packet.id]
        assert any(frame["length"] == 271 for frame in frames), frames
        oversized = await send("A", "C", payload + b"x", port=portnums_pb2.PRIVATE_APP)
        await check(
            lambda: any(
                station == "A"
                and p.get("decoded", {}).get("requestId") == oversized.id
                and p.get("decoded", {}).get("routing", {}).get("errorReason")
                == "TOO_LARGE"
                for station, p in events
            ),
            "oversized application packet rejected by Router",
        )
        assert not any(frame["id"] == oversized.id for frame in medium.frames)
        result["max_application_bytes"] = length
        result["max_ax25_bytes"] = 271
        assert all(
            process.poll() is None for process in processes.values()
        ), "a daemon exited"
        result["result"] = "PASS"
    except BaseException as error:
        result["result"] = "FAIL"
        result["error"] = repr(error)
        raise
    finally:
        result["frames"] = medium.frames
        (output / "results.json").write_text(json.dumps(result, indent=2) + "\n")
        pub.unsubscribe(received, "meshtastic.receive")
        for interface in interfaces.values():
            await asyncio.to_thread(interface.close)
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        for process in processes.values():
            try:
                await asyncio.to_thread(process.wait, timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        await medium.close()
        for log in log_files:
            log.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, required=True, help="new evidence directory"
    )
    args = parser.parse_args()
    asyncio.run(validate(args.binary.resolve(strict=True), args.output.resolve()))


if __name__ == "__main__":
    main()
