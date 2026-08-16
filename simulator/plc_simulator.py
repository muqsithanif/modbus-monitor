"""Modbus TCP server standing in for plant equipment.

Three slave units on one TCP port, which is how a serial-to-TCP gateway
presents a Modbus RTU segment: several RS485 devices behind one IP address,
told apart by unit id. Running against this lets the whole pipeline be
exercised without hardware.

Values move like the real things they imitate — mains voltage wanders around
nominal, a compressor heats under load, an energy counter only ever climbs —
because a simulator that emits flat numbers cannot exercise alarms or trends.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random
import sys
import time
from pathlib import Path

# Runs either as `python simulator/plc_simulator.py` or `python -m
# simulator.plc_simulator`; the first form needs the project root on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pymodbus.datastore import (
    ModbusSequentialDataBlock,
    ModbusServerContext,
    ModbusSlaveContext,
)
from pymodbus.server import StartAsyncTcpServer

from app.decoding import encode

log = logging.getLogger("simulator")

UNIT_METER = 1
UNIT_TRANSMITTER = 2
UNIT_MOTOR = 3

# 4-20 mA digitised the Siemens way: 4 mA -> 5530, 20 mA -> 27648.
RAW_4MA = 5530
RAW_20MA = 27648


def ma_to_raw(milliamps: float) -> int:
    return int(RAW_4MA + (milliamps - 4.0) / 16.0 * (RAW_20MA - RAW_4MA))


def eng_to_ma(value: float, eng_min: float, eng_max: float) -> float:
    frac = (value - eng_min) / (eng_max - eng_min)
    return 4.0 + frac * 16.0


class PlantSimulator:
    """Holds the physical state and writes it into the Modbus register banks."""

    def __init__(self, context: ModbusServerContext, fault_after: float | None = None):
        self.context = context
        self.started = time.time()
        self.energy_kwh = 12_483.0
        self.run_hours = 4_211.0
        self.motor_running = True
        self.fault_after = fault_after
        self.sensor_fault = False

    def _elapsed(self) -> float:
        return time.time() - self.started

    def step(self, dt: float) -> None:
        t = self._elapsed()

        # Inject a transmitter failure on request, so the fault path can be
        # demonstrated rather than only described.
        if self.fault_after is not None and t >= self.fault_after:
            self.sensor_fault = True

        # --- energy meter -------------------------------------------------
        # Voltage wanders around 230 V; load swings on a slow cycle plus noise.
        voltage = 230.0 + 6.0 * math.sin(t / 23.0) + random.uniform(-1.2, 1.2)
        load = 0.5 + 0.45 * math.sin(t / 17.0) + random.uniform(-0.04, 0.04)
        current = max(0.0, 55.0 * load)
        power_kw = voltage * current * 3 * 0.92 / 1000.0
        self.energy_kwh += power_kw * dt / 3600.0

        meter = self.context[UNIT_METER]
        meter.setValues(3, 0, encode(int(voltage * 10), "uint16"))
        meter.setValues(3, 1, encode(int(current * 100), "uint16"))
        meter.setValues(3, 2, encode(int(power_kw * 1000), "int32"))
        meter.setValues(3, 4, encode(int(self.energy_kwh * 10), "uint32"))

        # --- 4-20 mA transmitters ----------------------------------------
        # Outlet temperature tracks load with thermal lag, so it crosses the
        # 95 C alarm on sustained high load and falls back afterwards.
        temperature = 45.0 + 55.0 * load + 4.0 * math.sin(t / 31.0)
        pressure = 6.0 + 4.5 * load + random.uniform(-0.15, 0.15)

        tx = self.context[UNIT_TRANSMITTER]
        if self.sensor_fault:
            # Broken loop: current collapses below the 4 mA live zero.
            tx.setValues(4, 0, [1200])
        else:
            tx.setValues(4, 0, [ma_to_raw(eng_to_ma(temperature, 0.0, 150.0))])
        tx.setValues(4, 1, [ma_to_raw(eng_to_ma(pressure, 0.0, 16.0))])

        # --- motor starter -------------------------------------------------
        if self.motor_running:
            self.run_hours += dt / 3600.0
        # Occasional trip, then an automatic restart a while later.
        if self.motor_running and random.random() < 0.002:
            self.motor_running = False
            log.info("simulated motor trip")
        elif not self.motor_running and random.random() < 0.02:
            self.motor_running = True
            log.info("simulated motor restart")

        motor = self.context[UNIT_MOTOR]
        motor.setValues(1, 0, [1 if self.motor_running else 0])
        motor.setValues(1, 1, [0 if self.motor_running else 1])
        motor.setValues(3, 0, encode(int(self.run_hours * 10), "uint32"))

    async def run(self, dt: float = 1.0) -> None:
        while True:
            self.step(dt)
            await asyncio.sleep(dt)


def build_context() -> ModbusServerContext:
    def block() -> ModbusSequentialDataBlock:
        return ModbusSequentialDataBlock(0, [0] * 64)

    # single=False so each unit id addresses its own register bank, the way a
    # serial-to-TCP gateway fronts several RS485 devices on one IP.
    slaves = {
        unit: ModbusSlaveContext(di=block(), co=block(), hr=block(), ir=block())
        for unit in (UNIT_METER, UNIT_TRANSMITTER, UNIT_MOTOR)
    }
    return ModbusServerContext(slaves=slaves, single=False)


async def main(host: str, port: int, fault_after: float | None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(name)s  %(message)s")
    context = build_context()
    sim = PlantSimulator(context, fault_after=fault_after)
    sim.step(0.0)  # populate registers before the first client connects

    log.info("Modbus TCP simulator on %s:%d — units %d (meter), %d (transmitter), %d (motor)",
             host, port, UNIT_METER, UNIT_TRANSMITTER, UNIT_MOTOR)
    if fault_after:
        log.info("transmitter loop will be broken after %.0fs", fault_after)

    await asyncio.gather(
        StartAsyncTcpServer(context=context, address=(host, port)),
        sim.run(),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Modbus TCP plant simulator")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5020)
    ap.add_argument("--fault-after", type=float, default=None,
                    help="seconds before the 4-20 mA loop is broken, to demo fault handling")
    args = ap.parse_args()
    asyncio.run(main(args.host, args.port, args.fault_after))
