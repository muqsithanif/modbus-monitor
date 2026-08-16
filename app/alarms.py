"""Alarm evaluation with hysteresis.

The whole point of the deadband is that a value hovering on a threshold must
not raise and clear an alarm on every poll. An alarm trips at the threshold and
only clears once the value has come back past it by the deadband, which is the
standard behaviour operators expect from a control system.

State lives here rather than in the database because the decision depends on
what the alarm was doing a moment ago, not on the full history.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.config import AlarmRule


@dataclass(frozen=True)
class AlarmEvent:
    device: str
    register: str
    kind: str          # "high", "low", "fault", "digital"
    action: str        # "raised" or "cleared"
    value: float
    threshold: float | None
    at: datetime


@dataclass
class AlarmState:
    """Tracks which alarms are currently active for one register."""

    high_active: bool = False
    low_active: bool = False
    digital_active: bool = False
    fault_active: bool = False


@dataclass
class AlarmEngine:
    _state: dict[tuple[str, str], AlarmState] = field(default_factory=dict)

    def active(self) -> list[tuple[str, str, str]]:
        out = []
        for (device, register), st in self._state.items():
            for kind, on in (
                ("high", st.high_active),
                ("low", st.low_active),
                ("digital", st.digital_active),
                ("fault", st.fault_active),
            ):
                if on:
                    out.append((device, register, kind))
        return sorted(out)

    def evaluate(
        self,
        device: str,
        register: str,
        value: float,
        quality: str,
        rule: AlarmRule | None,
    ) -> list[AlarmEvent]:
        st = self._state.setdefault((device, register), AlarmState())
        now = datetime.now(timezone.utc)
        events: list[AlarmEvent] = []

        def emit(kind: str, action: str, threshold: float | None) -> None:
            events.append(
                AlarmEvent(device, register, kind, action, value, threshold, now)
            )

        # A sensor fault is its own alarm, and it suppresses the process alarms:
        # a broken transmitter reading zero must not also raise "low".
        if quality == "fault":
            if not st.fault_active:
                st.fault_active = True
                emit("fault", "raised", None)
            for attr, kind in (("high_active", "high"), ("low_active", "low")):
                if getattr(st, attr):
                    setattr(st, attr, False)
                    emit(kind, "cleared", None)
            return events

        if st.fault_active:
            st.fault_active = False
            emit("fault", "cleared", None)

        if rule is None:
            return events

        if rule.on_true:
            should_be_on = bool(value)
            if should_be_on and not st.digital_active:
                st.digital_active = True
                emit("digital", "raised", None)
            elif not should_be_on and st.digital_active:
                st.digital_active = False
                emit("digital", "cleared", None)
            return events

        if rule.high is not None:
            if not st.high_active and value >= rule.high:
                st.high_active = True
                emit("high", "raised", rule.high)
            elif st.high_active and value < rule.high - rule.deadband:
                st.high_active = False
                emit("high", "cleared", rule.high)

        if rule.low is not None:
            if not st.low_active and value <= rule.low:
                st.low_active = True
                emit("low", "raised", rule.low)
            elif st.low_active and value > rule.low + rule.deadband:
                st.low_active = False
                emit("low", "cleared", rule.low)

        return events
