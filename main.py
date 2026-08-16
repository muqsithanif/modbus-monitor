"""Run the poller and the dashboard together in one process.

They share the alarm engine deliberately: alarm state is a live thing, and the
dashboard should report what the poller currently believes, not re-derive it
from the database.
"""

from __future__ import annotations

import argparse
import asyncio
import logging

import uvicorn

from app.alarms import AlarmEngine
from app.config import load_config
from app.poller import Poller
from app.storage import Storage
from app.web import build_app

log = logging.getLogger("main")


async def run(config_path: str, db_path: str, host: str, port: int) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s  %(name)-9s %(message)s",
        datefmt="%H:%M:%S",
    )

    config = load_config(config_path)
    storage = Storage(db_path)
    alarms = AlarmEngine()
    poller = Poller(config=config, storage=storage, alarms=alarms)

    app = build_app(config, storage, alarms)
    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, log_level="warning")
    )

    log.info("dashboard on http://%s:%d", host, port)
    poll_task = asyncio.create_task(poller.run())
    try:
        await server.serve()
    finally:
        poller.stop()
        poll_task.cancel()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Modbus monitoring service")
    ap.add_argument("--config", default="config/devices.yaml")
    ap.add_argument("--db", default="data/monitor.db")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    asyncio.run(run(args.config, args.db, args.host, args.port))
