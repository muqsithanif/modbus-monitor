"""Load and validate the device register map.

Validation happens at load time rather than at poll time. A typo in
`devices.yaml` should stop the process at startup with a clear message, not
surface hours later as a silently wrong reading.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

FunctionCode = Literal["holding", "input", "coil", "discrete"]
DataType = Literal["uint16", "int16", "uint32", "int32", "bool"]

# Registers per data type. A 32-bit value occupies two consecutive 16-bit
# registers, which is why the poller cannot assume one address means one word.
WORDS = {"uint16": 1, "int16": 1, "uint32": 2, "int32": 2, "bool": 1}


class LinearScaling(BaseModel):
    type: Literal["linear"]
    gain: float = 1.0
    offset: float = 0.0

    def apply(self, raw: float) -> tuple[float, str]:
        return raw * self.gain + self.offset, "good"


class RangeScaling(BaseModel):
    """Analogue transmitter span, with the loop-fault floor that comes with it."""

    type: Literal["range"]
    raw_min: float
    raw_max: float
    eng_min: float
    eng_max: float
    underrange_raw: float | None = None

    @model_validator(mode="after")
    def spans_must_be_usable(self) -> "RangeScaling":
        if self.raw_max <= self.raw_min:
            raise ValueError("raw_max must be greater than raw_min")
        if self.eng_max == self.eng_min:
            raise ValueError("eng_max and eng_min must differ")
        if self.underrange_raw is not None and self.underrange_raw >= self.raw_min:
            raise ValueError("underrange_raw must sit below raw_min")
        return self

    def apply(self, raw: float) -> tuple[float, str]:
        # Below the live-zero floor the transmitter is not reading low, it is
        # not reading at all — a cut wire or a dead sensor. Reporting 0 °C here
        # would be worse than reporting nothing.
        if self.underrange_raw is not None and raw < self.underrange_raw:
            return self.eng_min, "fault"

        span_raw = self.raw_max - self.raw_min
        span_eng = self.eng_max - self.eng_min
        value = self.eng_min + (raw - self.raw_min) / span_raw * span_eng

        # Between the fault floor and 4 mA is a legitimate but out-of-spec
        # region: the loop is alive, the measurement is not trustworthy.
        quality = "good" if raw >= self.raw_min else "uncertain"
        return value, quality


class AlarmRule(BaseModel):
    high: float | None = None
    low: float | None = None
    # Hysteresis. Without it a value sitting on the threshold raises and clears
    # an alarm on every poll and buries the operator in noise.
    deadband: float = 0.0
    on_true: bool = False

    @model_validator(mode="after")
    def must_configure_something(self) -> "AlarmRule":
        if self.high is None and self.low is None and not self.on_true:
            raise ValueError("alarm needs at least one of: high, low, on_true")
        if self.high is not None and self.low is not None and self.low >= self.high:
            raise ValueError("alarm low must sit below high")
        return self


class RegisterSpec(BaseModel):
    name: str
    address: int = Field(ge=0)
    function: FunctionCode
    data_type: DataType
    unit: str = ""
    scaling: LinearScaling | RangeScaling | None = None
    alarm: AlarmRule | None = None

    @model_validator(mode="after")
    def coils_are_boolean(self) -> "RegisterSpec":
        bit_function = self.function in ("coil", "discrete")
        if bit_function and self.data_type != "bool":
            raise ValueError(f"{self.function} registers must use data_type bool")
        if not bit_function and self.data_type == "bool":
            raise ValueError("bool is only valid for coil or discrete registers")
        return self

    @property
    def word_count(self) -> int:
        return WORDS[self.data_type]


class DeviceSpec(BaseModel):
    name: str
    description: str = ""
    host: str
    port: int = Field(default=502, gt=0, lt=65536)
    unit_id: int = Field(default=1, ge=0, le=247)
    registers: list[RegisterSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def register_names_unique(self) -> "DeviceSpec":
        names = [r.name for r in self.registers]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate register names on {self.name}: {sorted(dupes)}")
        return self


class MonitorConfig(BaseModel):
    poll_interval_seconds: float = Field(default=2.0, gt=0)
    devices: list[DeviceSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def device_names_unique(self) -> "MonitorConfig":
        names = [d.name for d in self.devices]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate device names: {sorted(dupes)}")
        return self


def load_config(path: str | Path) -> MonitorConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return MonitorConfig.model_validate(raw)
