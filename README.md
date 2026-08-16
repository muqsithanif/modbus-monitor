# Modbus Monitor

Polls industrial equipment over **Modbus TCP**, converts raw registers into engineering units, evaluates alarms with hysteresis, and serves the result as a live dashboard.

Ships with a **plant simulator**, so the whole pipeline runs end to end without any hardware.

---

## Why the parts are shaped this way

Reading a register is the easy part. Everything below exists because plant data misbehaves in specific, well-known ways.

| Reality on site | What this does about it |
|---|---|
| A register is sixteen anonymous bits — Modbus has no type system | Data type is declared per point; 32-bit values are assembled with explicit word order |
| A 4-20 mA transmitter reads 0 mA when its wire is cut | Values below the live-zero floor are flagged **fault**, not reported as a low measurement |
| A value sitting on a threshold raises and clears every poll | Alarms use a **deadband**; they clear only after the value comes back past the threshold |
| A broken sensor would raise both "fault" and "low" | A fault **suppresses** process alarms on that point rather than joining them |
| One unreachable device could stall every other device | Each device polls independently, with its own exponential backoff |
| A dashboard silently showing the last good value | Unreachable points are recorded as **stale**, and shown as `—` |

Every device and register lives in `config/devices.yaml`. No device is hardcoded in Python — adding a meter is a config change, which is how gateway and SCADA software is actually configured.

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

To watch the fault path fire, break the transmitter loop 60 seconds in:

```bash
python simulator/plc_simulator.py --fault-after 60
```

The temperature point turns red, its quality flips to `fault`, and the alarm log shows the high alarm being cleared as the fault is raised.

---

## What the simulator pretends to be

Three slave units on one TCP port — the way a serial-to-TCP gateway fronts several RS485 devices behind a single IP address.

| Unit | Device | Points |
|---|---|---|
| 1 | Three-phase energy meter | voltage, current, active power *(int32)*, energy counter *(uint32)* |
| 2 | 4-20 mA transmitters | outlet temperature, outlet pressure |
| 3 | Motor starter | running coil, fault coil, run hours *(uint32)* |

Values move like the things they imitate: mains voltage wanders around nominal, outlet temperature tracks load with thermal lag and crosses its alarm threshold under sustained load, the energy counter only ever climbs, and the motor trips occasionally and restarts.

---

## Scaling

Two kinds, both declared in config.

**Linear** — `raw × gain + offset`. A meter reporting 2338 for 233.8 V uses `gain: 0.1`.

**Range** — maps a raw span onto an engineering span, for analogue transmitters:

```yaml
scaling:
  type: range
  raw_min: 5530        # 4 mA
  raw_max: 27648       # 20 mA
  eng_min: 0.0
  eng_max: 150.0
  underrange_raw: 4700 # below this the loop is broken
```

The `underrange_raw` line is the important one. A 4-20 mA loop carries its own diagnostic: the live zero at 4 mA means a healthy sensor reading its minimum still draws current. Nothing at all means a cut wire. Without that floor, a broken transmitter reports a confident 0 °C.

Between the floor and 4 mA the loop is alive but out of calibrated span, so the reading is marked **uncertain** rather than good or faulted.

---

## Quality flags

Every stored reading carries one. A number without its quality is not usable.

| Flag | Meaning |
|---|---|
| `good` | Read successfully, within calibrated span |
| `uncertain` | Read successfully, below the calibrated span |
| `fault` | Sensor or loop failure — the value is not a measurement |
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

32 tests, covering the behaviour that is easy to get wrong rather than the getters:

- **Decoding** — a 32-bit value with its words swapped stays plausible but is wrong by orders of magnitude; `0xFFFF` is 65535 or -1 depending only on the declared type
- **Scaling** — 12 mA lands at mid-span; a broken loop is a fault and not a cold reading; an inverted raw span is rejected at load time
- **Alarms** — dropping just below a threshold does *not* clear an alarm, that is what the deadband is for; a fault clears the high alarm rather than adding to it; points without rules never alarm

Config validation is deliberately strict and happens at startup: a coil declared as `uint16`, an alarm with no conditions, a `low` above its `high`, duplicate register names — all refuse to load rather than surfacing hours later as a wrong reading.

An end-to-end check runs the simulator, poller, and API together and verifies live values land in their expected physical ranges.

---

## What this is not

A single-process service writing to SQLite, suitable for one site and a modest point count. A real deployment would want a time-series database rather than SQLite, Modbus RTU over serial alongside TCP, write support for setpoints, and authentication on the dashboard. Those are deliberate omissions.

Nothing here should sit in a safety function. It reads and reports; it does not control.

---

Built by [Muqsit Muhammad Hanif](https://github.com/muqsithanif) · muqsithanif29@gmail.com
