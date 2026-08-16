from app.alarms import AlarmEngine
from app.config import AlarmRule

HIGH = AlarmRule(high=95.0, deadband=3.0)
BAND = AlarmRule(high=245.0, low=200.0, deadband=2.0)
DIGITAL = AlarmRule(on_true=True)


def kinds(events):
    return [(e.kind, e.action) for e in events]


def test_no_alarm_below_threshold():
    eng = AlarmEngine()
    assert eng.evaluate("d", "t", 80.0, "good", HIGH) == []


def test_alarm_raises_once_and_stays_raised():
    eng = AlarmEngine()
    assert kinds(eng.evaluate("d", "t", 96.0, "good", HIGH)) == [("high", "raised")]
    # Still above threshold: no second event. Operators must not be re-notified
    # every poll for the same condition.
    assert eng.evaluate("d", "t", 97.0, "good", HIGH) == []


def test_deadband_prevents_chatter_at_the_threshold():
    eng = AlarmEngine()
    eng.evaluate("d", "t", 96.0, "good", HIGH)          # raised at 95
    # Dropping just below the threshold must NOT clear it — that is the whole
    # point of hysteresis. It has to fall past 95 - 3 = 92.
    assert eng.evaluate("d", "t", 94.0, "good", HIGH) == []
    assert eng.evaluate("d", "t", 93.0, "good", HIGH) == []
    assert kinds(eng.evaluate("d", "t", 91.5, "good", HIGH)) == [("high", "cleared")]


def test_low_alarm_uses_deadband_in_the_other_direction():
    eng = AlarmEngine()
    assert kinds(eng.evaluate("d", "v", 199.0, "good", BAND)) == [("low", "raised")]
    assert eng.evaluate("d", "v", 201.0, "good", BAND) == []   # inside deadband
    assert kinds(eng.evaluate("d", "v", 203.0, "good", BAND)) == [("low", "cleared")]


def test_high_and_low_are_independent():
    eng = AlarmEngine()
    eng.evaluate("d", "v", 250.0, "good", BAND)
    assert ("d", "v", "high") in eng.active()
    eng.evaluate("d", "v", 190.0, "good", BAND)
    active = eng.active()
    assert ("d", "v", "low") in active
    assert ("d", "v", "high") not in active


def test_sensor_fault_raises_and_suppresses_process_alarms():
    eng = AlarmEngine()
    eng.evaluate("d", "t", 99.0, "good", HIGH)   # high alarm active
    events = eng.evaluate("d", "t", 0.0, "fault", HIGH)
    # A broken transmitter must not also read as a low process value; the fault
    # replaces the process alarm rather than joining it.
    assert ("fault", "raised") in kinds(events)
    assert ("high", "cleared") in kinds(events)
    assert [k for k, _ in kinds(events) if k == "low"] == []


def test_fault_clears_when_the_sensor_recovers():
    eng = AlarmEngine()
    eng.evaluate("d", "t", 0.0, "fault", HIGH)
    assert kinds(eng.evaluate("d", "t", 40.0, "good", HIGH)) == [("fault", "cleared")]


def test_digital_alarm_follows_the_bit():
    eng = AlarmEngine()
    assert kinds(eng.evaluate("d", "fault_bit", 1, "good", DIGITAL)) == [("digital", "raised")]
    assert eng.evaluate("d", "fault_bit", 1, "good", DIGITAL) == []
    assert kinds(eng.evaluate("d", "fault_bit", 0, "good", DIGITAL)) == [("digital", "cleared")]


def test_registers_without_rules_never_alarm():
    eng = AlarmEngine()
    assert eng.evaluate("d", "energy", 999999.0, "good", None) == []


def test_active_list_tracks_state_across_points():
    eng = AlarmEngine()
    eng.evaluate("m", "current", 70.0, "good", AlarmRule(high=60.0, deadband=1.0))
    eng.evaluate("t", "temp", 99.0, "good", HIGH)
    assert eng.active() == [("m", "current", "high"), ("t", "temp", "high")]
