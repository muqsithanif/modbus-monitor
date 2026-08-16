"""SQLite persistence for readings and alarm events.

Two tables, both append-only. `readings` carries the quality flag alongside the
value, because a number without its quality is not usable — a stored 0.0 means
nothing unless you also know whether the sensor was working.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.alarms import AlarmEvent

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device      TEXT NOT NULL,
    register    TEXT NOT NULL,
    value       REAL NOT NULL,
    unit        TEXT,
    quality     TEXT NOT NULL,
    raw         INTEGER,
    recorded_at TEXT NOT NULL
);

-- Every read path filters device+register first, then time.
CREATE INDEX IF NOT EXISTS ix_readings_point_time
    ON readings (device, register, recorded_at);

CREATE TABLE IF NOT EXISTS alarm_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    device    TEXT NOT NULL,
    register  TEXT NOT NULL,
    kind      TEXT NOT NULL,
    action    TEXT NOT NULL,
    value     REAL,
    threshold REAL,
    at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_alarm_time ON alarm_events (at);
"""


class Storage:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def save_readings(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        stamp = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO readings (device, register, value, unit, quality, raw, recorded_at) "
                "VALUES (:device, :register, :value, :unit, :quality, :raw, :recorded_at)",
                [{**r, "recorded_at": r.get("recorded_at", stamp)} for r in rows],
            )
        return len(rows)

    def save_alarm_events(self, events: list[AlarmEvent]) -> int:
        if not events:
            return 0
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO alarm_events (device, register, kind, action, value, threshold, at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (e.device, e.register, e.kind, e.action, e.value, e.threshold,
                     e.at.isoformat())
                    for e in events
                ],
            )
        return len(events)

    def latest(self) -> list[dict]:
        """Most recent reading for every point, for the live dashboard tiles."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                -- `raw` travels with the scaled value on purpose: during
                -- commissioning the first question about a wrong reading is
                -- always whether the scaling is off or the register is.
                SELECT r.device, r.register, r.value, r.unit, r.quality,
                       r.raw, r.recorded_at
                FROM readings r
                JOIN (
                    SELECT device, register, MAX(id) AS max_id
                    FROM readings GROUP BY device, register
                ) m ON r.id = m.max_id
                ORDER BY r.device, r.register
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def history(self, device: str, register: str, limit: int = 200) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT value, quality, recorded_at FROM readings "
                "WHERE device = ? AND register = ? "
                "ORDER BY id DESC LIMIT ?",
                (device, register, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def recent_alarms(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT device, register, kind, action, value, threshold, at "
                "FROM alarm_events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
