import pytest

from app.decoding import decode, encode


def test_uint16_roundtrip():
    assert decode(encode(2301, "uint16"), "uint16") == 2301


def test_int16_handles_negative():
    assert decode(encode(-1234, "int16"), "int16") == -1234


def test_uint16_reads_the_top_of_the_range():
    assert decode([0xFFFF], "uint16") == 65535


def test_int16_reads_the_same_bits_as_negative_one():
    # Same sixteen bits, different declared type — this is exactly the mistake
    # that makes a field reading look absurd.
    assert decode([0xFFFF], "int16") == -1


def test_uint32_spans_two_registers():
    assert decode([0x0001, 0x86A0], "uint32") == 100_000


def test_int32_handles_negative_power():
    assert decode(encode(-45_000, "int32"), "int32") == -45_000


def test_word_order_matters():
    # Swapping the two words is the classic 32-bit Modbus bug: the value stays
    # plausible but is wrong by orders of magnitude.
    assert decode([0x0001, 0x0000], "uint32") == 65536
    assert decode([0x0000, 0x0001], "uint32") == 1


def test_bool_is_truthy_not_bitwise():
    assert decode([1], "bool") == 1
    assert decode([0], "bool") == 0


def test_wrong_word_count_is_rejected():
    with pytest.raises(ValueError):
        decode([1], "uint32")
    with pytest.raises(ValueError):
        decode([1, 2], "uint16")
