# Modbus Monitor

Polls industrial equipment over Modbus TCP, converts raw registers into engineering units, evaluates alarms with hysteresis, and serves the result as a live dashboard.

A plant simulator ships with it, so the pipeline runs end to end without hardware.

---

## Why the parts are shaped this way

Reading a register is straightforward. Everything below exists because plant data misbehaves in specific, documented ways.

| Reality on site | Response in this system |
|---|---|
| A register holds sixteen anonymous bits, since Modbus defines no type system | Data type is declared per point, and 32-bit values are assembled with explicit word order |
| A 4-20 mA transmitter reads 0 mA when its wire is cut | Values below the live-zero floor are flagged as **fault** rather than reported as a low measurement |
| A value resting on a threshold raises and clears on every poll | Alarms use a **deadband** and clear only after the value returns past the threshold |
| A broken sensor would raise both "fault" and "low" | A fault **suppresses** process alarms on that point instead of joining them |
| One unreachable device could stall every other device | Each device polls independently, with its own exponential backoff |
| A dashboard displaying the last good value without saying so | Unreachable points are recorded as **stale** and shown as `—` |

Every device and register lives in `config/devices.yaml`. No device is hardcoded in Python, so adding a meter is a configuration change. Gateway and SCADA products are configured the same way.

---

## Running it

```bash
python -m venv .venv
.venv/Scripts/activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# terminal 1 — the simulated plant
python simulator/plc_simulator.py

# terminal 2 — poller + dashboard
python main.py
```

Open <http://127.0.0.1:8000>.

To exercise the fault path, break the transmitter loop 60 seconds in:

```bash
python simulator/plc_simulator.py --fault-after 60
```

The temperature point turns red, its quality flips to `fault`, and the alarm log records the high alarm clearing as the fault is raised.

---

## What the simulator represents

Three slave units behind one TCP port, matching how a serial-to-TCP gateway fronts several RS485 devices on a single IP address.

| Unit | Device | Points |
|---|---|---|
| 1 | Three-phase energy meter | voltage, current, active power *(int32)*, energy counter *(uint32)* |
| 2 | 4-20 mA transmitters | outlet temperature, outlet pressure |
| 3 | Motor starter | running coil, fault coil, run hours *(uint32)* |

Values move the way the physical equipment moves. Mains voltage wanders around nominal. Outlet temperature tracks load with thermal lag and crosses its alarm threshold under sustained load. The energy counter increases monotonically. The motor trips at intervals and restarts.

---

## Scaling

Two forms, both declared in configuration.

**Linear**, computed as `raw × gain + offset`. A meter reporting 2338 for 233.8 V uses `gain: 0.1`.

**Range**, mapping a raw span onto an engineering span for analogue transmitters:

```yaml
scaling:
  type: range
  raw_min: 5530        # 4 mA
  raw_max: 27648       # 20 mA
  eng_min: 0.0
  eng_max: 150.0
  underrange_raw: 4700 # below this the loop is broken
```

The `underrange_raw` line carries the diagnostic value. A 4-20 mA loop encodes its own health: the live zero at 4 mA means a healthy sensor reading its minimum still draws current, so an absence of current indicates a cut wire. Without that floor, a broken transmitter reports a confident 0 °C.

Between the floor and 4 mA the loop is alive but outside its calibrated span, so the reading is marked **uncertain** rather than good or faulted.

---

## Quality flags

Every stored reading carries one. A number without its quality flag cannot be used.

| Flag | Meaning |
|---|---|
| `good` | Read successfully, within calibrated span |
| `uncertain` | Read successfully, below the calibrated span |
| `fault` | Sensor or loop failure; the value is not a measurement |
| `stale` | Device unreachable this cycle |

---

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Dashboard |
| `GET` | `/api/latest` | Current value of every point, plus active alarms |
| `GET` | `/api/history/{device}/{register}` | Recent samples for one point |
| `GET` | `/api/alarms` | Alarm event log |
| `GET` | `/api/points` | Configured register map |
| `GET` | `/api/health` | Device and point counts |

---

## Tests

```bash
pytest -q
```

32 tests, covering the behaviour that is easy to get wrong rather than the accessors:

- **Decoding.** A 32-bit value with its words swapped remains plausible while being wrong by orders of magnitude; `0xFFFF` reads as 65535 or as -1 depending on the declared type
- **Scaling.** 12 mA lands at mid-span; a broken loop registers as a fault rather than a cold reading; an inverted raw span is rejected at load time
- **Alarms.** Dropping just below a threshold does not clear an alarm, which is the purpose of the deadband; a fault clears the high alarm rather than adding to it; points without rules never alarm

Config validation is strict and runs at startup. A coil declared as `uint16`, an alarm with no conditions, a `low` above its `high`, or duplicate register names all refuse to load, rather than surfacing hours later as a wrong reading.

An end-to-end check runs the simulator, poller, and API together and verifies that live values land in their expected physical ranges.

---

## What this is not

A single-process service writing to SQLite, suited to one site and a modest point count. A production deployment would want a time-series database in place of SQLite, Modbus RTU over serial alongside TCP, write support for setpoints, and authentication on the dashboard. Those omissions are deliberate.

Nothing here belongs in a safety function. The system reads and reports, and does not control.

---

Built by [Muqsit Muhammad Hanif](https://github.com/muqsithanif) · muqsithanif29@gmail.com
