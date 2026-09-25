"""The poller against the simulator over a real TCP socket.

The other tests cover decoding, scaling and alarms without a network. This
one covers the Modbus layer itself, which is what broke when pymodbus
changed its client signatures and nothing noticed.
"""

import asyncio
import socket
from pathlib import Path

from pymodbus.server import ServerAsyncStop, StartAsyncTcpServer

from app.alarms import AlarmEngine
from app.config import load_config
from app.poller import Poller
from app.storage import Storage
from simulator.plc_simulator import PlantSimulator, build_context

CONFIG = Path(__file__).resolve().parents[1] / "config" / "devices.yaml"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_poller_reads_every_register_from_the_simulator(tmp_path):
    port = free_port()
    config = load_config(CONFIG)
    for device in config.devices:
        device.host, device.port = "127.0.0.1", port

    async def scenario():
        context = build_context()
        PlantSimulator(context).step(0.0)
        server = asyncio.create_task(StartAsyncTcpServer(context=context, address=("127.0.0.1", port)))
        await asyncio.sleep(0.5)
        poller = Poller(config=config, storage=Storage(str(tmp_path / "monitor.db")), alarms=AlarmEngine())
        try:
            rows = []
            for link in poller.links.values():
                device_rows, _ = await poller.poll_device(link)
                rows.extend(device_rows)
            return rows
        finally:
            for link in poller.links.values():
                if link.client is not None:
                    link.client.close()
            await ServerAsyncStop()
            server.cancel()

    rows = asyncio.run(scenario())

    expected = sum(len(d.registers) for d in config.devices)
    assert len(rows) == expected
    assert all(r["quality"] == "good" for r in rows), [r for r in rows if r["quality"] != "good"]
    voltage = next(r["value"] for r in rows if r["register"] == "voltage_l1")
    assert 220.0 < voltage < 240.0
