# Modbus Monitor

Polls industrial equipment over the network, turns its raw numbers into real measurements, decides when those measurements should raise an alarm, and shows the result on a live dashboard.

A plant simulator ships alongside it, so the whole pipeline runs end to end without any hardware.

---

## The problem with reading a meter

**Modbus** is the protocol most industrial equipment speaks. It is old, simple, and almost universal, and its simplicity is the source of the work here.

A Modbus device exposes a list of numbered slots called registers. Reading one gives you sixteen bits and nothing else. The protocol does not tell you whether those bits are a whole number or half of a larger one, whether they are signed, what unit they represent, or what scale to apply. All of that lives in the device's manual and has to be supplied by the software reading it.

So a working monitor is not mostly about the protocol. It is about everything that has to be layered on top before a register value becomes a number an operator can act on.

---

## Why the parts are shaped this way

Each row below exists because plant data misbehaves in a specific, documented way.

| What happens on site | What this system does about it |
|---|---|
| A register holds sixteen anonymous bits, and Modbus defines no types | The data type is declared per point, and 32-bit values are assembled from two registers with the word order stated explicitly |
| A 4-20 mA transmitter reads 0 mA when its wire is cut | Readings below the live-zero floor are flagged as a **fault** rather than reported as a very low measurement |
| A value sitting exactly on an alarm threshold raises and clears on every single poll | Alarms carry a **deadband**, so an alarm clears only after the value returns past the threshold by a margin |
| A broken sensor would otherwise raise both "fault" and "low reading" at once | A fault **suppresses** the process alarms on that point instead of joining them, so the operator sees one problem, not two |
| One unreachable device could stall polling for every other device | Each device is polled independently, with its own retry backoff |
| A dashboard keeps showing the last good value and never says it is old | Unreachable points are recorded as **stale** and displayed as `—` |

Every device and register lives in `config/devices.yaml`. Nothing is hardcoded in Python, so adding a meter is a configuration change rather than a code change. Commercial gateway and SCADA products are configured the same way, for the same reason.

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

To watch the fault handling work, break the transmitter loop sixty seconds in:

```bash
python simulator/plc_simulator.py --fault-after 60
```

The temperature point turns red, its quality flips to `fault`, and the alarm log shows the high-temperature alarm being cleared as the fault is raised. That is the suppression rule from the table above, visible in one screen.

---

## What the simulator stands in for

Three slave devices sharing one TCP port, which is how a serial-to-Ethernet gateway presents several RS485 devices behind a single IP address.

| Unit | Device | Points |
|---|---|---|
| 1 | Three-phase energy meter | Voltage, current, active power *(32-bit)*, energy counter *(32-bit unsigned)* |
| 2 | 4-20 mA transmitters | Outlet temperature, outlet pressure |
| 3 | Motor starter | Running contact, fault contact, run hours *(32-bit unsigned)* |

The values move the way the real equipment moves, not as random noise. Mains voltage wanders around its nominal figure. Outlet temperature follows load with thermal lag and crosses its alarm threshold under sustained demand. The energy counter only ever increases. The motor trips occasionally and restarts.

That fidelity matters because a monitor tested against random numbers will pass tests that a real plant would fail.

---

## Turning registers into measurements

Two forms of conversion, both declared in configuration rather than in code.

**Linear** conversion is `raw × gain + offset`. A meter reporting 2338 for 233.8 volts uses a gain of 0.1.

**Range** conversion maps a span of raw values onto a span of engineering values, which is what analogue transmitters need:

```yaml
scaling:
  type: range
  raw_min: 5530        # 4 mA
  raw_max: 27648       # 20 mA
  eng_min: 0.0
  eng_max: 150.0
  underrange_raw: 4700 # below this the loop is broken
```

The last line is the one that matters most, and it needs the convention explained.

An industrial transmitter reports its measurement as a current between 4 and 20 milliamps. The lower bound is 4 rather than 0 on purpose, and it is called a **live zero**. A healthy sensor reading its absolute minimum still draws 4 mA, so an absence of current cannot be a valid measurement. It can only mean a broken wire, a dead transmitter, or a disconnected terminal.

`underrange_raw` is the floor below which the system stops believing the reading. Without it, a transmitter with a cut cable reports a confident and entirely fictional 0 °C, and every downstream alarm behaves as though the process were cold.

Between that floor and the 4 mA point the loop is alive but reading outside its calibrated span, so the value is marked **uncertain** rather than either trusted or discarded.

---

## Quality flags

Every stored reading carries one, because a number without its quality cannot be acted on.

| Flag | Meaning |
|---|---|
| `good` | Read successfully, within the calibrated span |
| `uncertain` | Read successfully, below the calibrated span |
| `fault` | Sensor or loop failure. The value is not a measurement |
| `stale` | The device could not be reached this cycle |

---

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Dashboard |
| `GET` | `/api/latest` | Current value of every point, plus active alarms |
| `GET` | `/api/history/{device}/{register}` | Recent samples for one point |
| `GET` | `/api/alarms` | Alarm event log |
| `GET` | `/api/points` | The configured register map |
| `GET` | `/api/health` | Device and point counts |

---

## Tests

```bash
pytest -q
```

Thirty-three tests, aimed at the behaviour that is easy to get wrong rather than at accessors.

**Decoding.** A 32-bit value assembled with its two halves in the wrong order stays plausible while being wrong by orders of magnitude, which is why word order is declared rather than assumed. The value `0xFFFF` reads as 65535 or as −1 depending entirely on the declared type.

**Scaling.** A 12 mA input lands at mid-span. A broken loop registers as a fault rather than a cold reading. A range configured with its minimum above its maximum is rejected when the file loads.

**Alarms.** Dropping just below a threshold does not clear an alarm, which is the whole purpose of the deadband. A fault clears the high alarm rather than adding to it. Points with no rules configured never alarm.

Configuration validation is deliberately strict and runs at startup rather than on first use. A coil declared as a 16-bit integer, an alarm with no conditions, a low limit above its high limit, or two registers sharing a name all refuse to load. Catching those at startup means the failure appears immediately with a clear message, instead of surfacing hours later as a wrong reading nobody questions.

One test runs the simulator and the poller over a real TCP socket and checks that every configured register comes back with good quality and a plausible value. It exists because a pymodbus release changed the client signatures and every other test still passed.

---

## What this is not

A single-process service writing to SQLite, sized for one site and a modest number of points. A production deployment would want a time-series database instead of SQLite, Modbus over serial alongside TCP, write support for changing setpoints, and authentication on the dashboard. Those omissions are deliberate, and naming them is more useful than pretending the scope is larger than it is.

Nothing here belongs in a safety function. The system reads and reports. It does not control.

---

Built by [Muqsit Muhammad Hanif](https://github.com/muqsithanif) · muqsithanif29@gmail.com
