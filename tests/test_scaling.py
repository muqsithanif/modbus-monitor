import pytest
from pydantic import ValidationError

from app.config import AlarmRule, DeviceSpec, LinearScaling, RangeScaling, RegisterSpec

RAW_4MA = 5530
RAW_20MA = 27648


def temp_scaling(**over):
    base = dict(type="range", raw_min=RAW_4MA, raw_max=RAW_20MA,
                eng_min=0.0, eng_max=150.0, underrange_raw=4700)
    return RangeScaling(**{**base, **over})


def test_linear_scaling_applies_gain_and_offset():
    s = LinearScaling(type="linear", gain=0.1, offset=0.0)
    value, quality = s.apply(2301)
    assert value == pytest.approx(230.1)
    assert quality == "good"


def test_range_scaling_endpoints():
    s = temp_scaling()
    assert s.apply(RAW_4MA)[0] == pytest.approx(0.0)
    assert s.apply(RAW_20MA)[0] == pytest.approx(150.0)


def test_range_scaling_midpoint():
    # 12 mA is the middle of a 4-20 mA span, so it must land at 75 C.
    raw_12ma = RAW_4MA + (RAW_20MA - RAW_4MA) // 2
    value, quality = temp_scaling().apply(raw_12ma)
    assert value == pytest.approx(75.0, abs=0.05)
    assert quality == "good"


def test_broken_loop_is_a_fault_not_a_low_reading():
    # This is the case that matters. A cut wire drives the loop below the
    # live-zero floor; reporting 0 C would look like a plausible cold reading.
    value, quality = temp_scaling().apply(1200)
    assert quality == "fault"


def test_between_fault_floor_and_live_zero_is_uncertain():
    value, quality = temp_scaling().apply(5000)
    assert quality == "uncertain"
    assert value < 0  # below the calibrated span, and honest about it


def test_range_rejects_inverted_raw_span():
    with pytest.raises(ValidationError):
        RangeScaling(type="range", raw_min=27648, raw_max=5530,
                     eng_min=0.0, eng_max=150.0)


def test_underrange_must_sit_below_the_span():
    with pytest.raises(ValidationError):
        temp_scaling(underrange_raw=6000)


def test_alarm_needs_at_least_one_condition():
    with pytest.raises(ValidationError):
        AlarmRule(deadband=2.0)


def test_alarm_low_must_be_below_high():
    with pytest.raises(ValidationError):
        AlarmRule(high=50.0, low=80.0)


def test_coil_must_be_boolean():
    with pytest.raises(ValidationError):
        RegisterSpec(name="x", address=0, function="coil", data_type="uint16")


def test_bool_only_valid_for_bit_functions():
    with pytest.raises(ValidationError):
        RegisterSpec(name="x", address=0, function="holding", data_type="bool")


def test_word_count_reflects_data_type():
    r16 = RegisterSpec(name="a", address=0, function="holding", data_type="uint16")
    r32 = RegisterSpec(name="b", address=1, function="holding", data_type="int32")
    assert (r16.word_count, r32.word_count) == (1, 2)


def test_duplicate_register_names_rejected():
    with pytest.raises(ValidationError):
        DeviceSpec(
            name="d", host="127.0.0.1",
            registers=[
                {"name": "same", "address": 0, "function": "holding", "data_type": "uint16"},
                {"name": "same", "address": 1, "function": "holding", "data_type": "uint16"},
            ],
        )
