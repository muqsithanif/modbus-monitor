"""Read-only HTTP surface: JSON for machines, one page for humans."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.alarms import AlarmEngine
from app.config import MonitorConfig
from app.storage import Storage

TEMPLATE = Path(__file__).parent.parent / "web" / "dashboard.html"


def build_app(config: MonitorConfig, storage: Storage, alarms: AlarmEngine) -> FastAPI:
    app = FastAPI(
        title="Modbus Monitor",
        description="Polls industrial devices over Modbus TCP and serves their values, "
                    "quality flags, and alarm history.",
        version="1.0.0",
    )
    api = APIRouter(prefix="/api", tags=["api"])

    # Flatten the register map once so the UI can label points without
    # re-reading the config on every request.
    points = {
        (d.name, r.name): {
            "device": d.name,
            "register": r.name,
            "unit": r.unit,
            "description": d.description,
            "has_alarm": r.alarm is not None,
        }
        for d in config.devices
        for r in d.registers
    }

    @api.get("/points")
    def list_points() -> list[dict]:
        return list(points.values())

    @api.get("/latest")
    def latest() -> dict:
        rows = storage.latest()
        for row in rows:
            meta = points.get((row["device"], row["register"]), {})
            row["has_alarm"] = meta.get("has_alarm", False)
        return {
            "points": rows,
            "active_alarms": [
                {"device": d, "register": r, "kind": k} for d, r, k in alarms.active()
            ],
        }

    @api.get("/history/{device}/{register}")
    def history(device: str, register: str,
                limit: int = Query(default=120, ge=1, le=2000)) -> dict:
        if (device, register) not in points:
            raise HTTPException(status_code=404, detail="Unknown point")
        return {
            "device": device,
            "register": register,
            "unit": points[(device, register)]["unit"],
            "samples": storage.history(device, register, limit),
        }

    @api.get("/alarms")
    def alarm_log(limit: int = Query(default=50, ge=1, le=500)) -> list[dict]:
        return storage.recent_alarms(limit)

    @api.get("/health")
    def health() -> dict:
        return {"status": "ok", "devices": len(config.devices), "points": len(points)}

    app.include_router(api)

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        return TEMPLATE.read_text(encoding="utf-8")

    return app
