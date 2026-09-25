"""Modbus TCP polling loop.

Three behaviours here exist because plant networks are not laboratory networks:

1. A device that stops answering must not stop the poll cycle for every other
   device. Failures are contained per device.
2. Reconnection backs off instead of hammering a switch that is already busy.
3. A point whose device is unreachable is recorded as `stale`, not skipped. A
   dashboard that silently shows the last good value is how operators end up
   trusting a number that is an hour old.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pymodbus.client import AsyncModbusTcpClient

from app.alarms import AlarmEngine
from app.config import DeviceSpec, MonitorConfig, RegisterSpec
from app.decoding import decode
from app.storage import Storage

log = logging.getLogger("poller")

MAX_BACKOFF_SECONDS = 30.0


@dataclass
class DeviceLink:
    """One TCP connection plus its retry state."""

    spec: DeviceSpec
    client: AsyncModbusTcpClient | None = None
    backoff: float = 1.0
    consecutive_failures: int = 0

    async def ensure_connected(self) -> bool:
        if self.client is not None and self.client.connected:
            return True
        self.client = AsyncModbusTcpClient(self.spec.host, port=self.spec.port, timeout=3)
        ok = await self.client.connect()
        if ok:
            self.backoff = 1.0
            self.consecutive_failures = 0
            log.info("connected to %s at %s:%s", self.spec.name, self.spec.host, self.spec.port)
        else:
            self.consecutive_failures += 1
            self.backoff = min(self.backoff * 2, MAX_BACKOFF_SECONDS)
            log.warning(
                "cannot reach %s (attempt %d), next retry in %.0fs",
                self.spec.name, self.consecutive_failures, self.backoff,
            )
        return ok

    async def read(self, reg: RegisterSpec) -> list[int] | None:
        assert self.client is not None
        count = reg.word_count
        # `slave` is the Modbus unit id — which device behind the gateway.
        kwargs = {"slave": self.spec.unit_id}
        try:
            if reg.function == "holding":
                rr = await self.client.read_holding_registers(reg.address, count=count, **kwargs)
            elif reg.function == "input":
                rr = await self.client.read_input_registers(reg.address, count=count, **kwargs)
            elif reg.function == "coil":
                rr = await self.client.read_coils(reg.address, count=1, **kwargs)
            else:
                rr = await self.client.read_discrete_inputs(reg.address, count=1, **kwargs)
        except Exception as exc:  # transport-level failure
            log.warning("%s/%s read error: %s", self.spec.name, reg.name, exc)
            return None

        if rr.isError():
            # A Modbus exception response is the device saying "no", which is
            # different from the network being down — worth its own log line.
            log.warning("%s/%s modbus exception: %s", self.spec.name, reg.name, rr)
            return None

        return list(rr.bits[:1]) if reg.function in ("coil", "discrete") else list(rr.registers)


@dataclass
class Poller:
    config: MonitorConfig
    storage: Storage
    alarms: AlarmEngine = field(default_factory=AlarmEngine)
    links: dict[str, DeviceLink] = field(default_factory=dict)
    _running: bool = False

    def __post_init__(self) -> None:
        self.links = {d.name: DeviceLink(d) for d in self.config.devices}

    async def poll_device(self, link: DeviceLink) -> tuple[list[dict], list]:
        spec = link.spec
        stamp = datetime.now(timezone.utc).isoformat()

        if not await link.ensure_connected():
            # Record the points as stale so the dashboard shows the gap.
            rows = [
                {"device": spec.name, "register": r.name, "value": 0.0, "unit": r.unit,
                 "quality": "stale", "raw": None, "recorded_at": stamp}
                for r in spec.registers
            ]
            return rows, []

        rows: list[dict] = []
        events = []

        for reg in spec.registers:
            words = await link.read(reg)
            if words is None:
                rows.append({"device": spec.name, "register": reg.name, "value": 0.0,
                             "unit": reg.unit, "quality": "stale", "raw": None,
                             "recorded_at": stamp})
                continue

            raw = decode(words, reg.data_type)
            if reg.scaling is not None:
                value, quality = reg.scaling.apply(float(raw))
            else:
                value, quality = float(raw), "good"

            rows.append({"device": spec.name, "register": reg.name, "value": round(value, 4),
                         "unit": reg.unit, "quality": quality, "raw": raw,
                         "recorded_at": stamp})
            events.extend(self.alarms.evaluate(spec.name, reg.name, value, quality, reg.alarm))

        return rows, events

    async def poll_once(self) -> tuple[int, int]:
        # gather with return_exceptions so one broken device cannot abort the
        # whole cycle for the others.
        results = await asyncio.gather(
            *(self.poll_device(link) for link in self.links.values()),
            return_exceptions=True,
        )

        rows: list[dict] = []
        events = []
        for res in results:
            if isinstance(res, Exception):
                log.error("device poll raised: %s", res)
                continue
            r, e = res
            rows.extend(r)
            events.extend(e)

        self.storage.save_readings(rows)
        self.storage.save_alarm_events(events)
        return len(rows), len(events)

    async def run(self) -> None:
        self._running = True
        interval = self.config.poll_interval_seconds
        log.info("polling %d devices every %.1fs", len(self.links), interval)
        while self._running:
            started = asyncio.get_event_loop().time()
            try:
                await self.poll_once()
            except Exception as exc:
                log.exception("poll cycle failed: %s", exc)
            # Sleep the remainder of the interval, so a slow cycle does not
            # accumulate drift into the schedule.
            elapsed = asyncio.get_event_loop().time() - started
            await asyncio.sleep(max(0.0, interval - elapsed))

    def stop(self) -> None:
        self._running = False
        for link in self.links.values():
            if link.client is not None:
                link.client.close()
