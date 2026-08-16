"""Turn raw Modbus words into numbers.

Modbus has no type system — every register is sixteen anonymous bits, and the
meaning is a convention between the two ends. Getting word order wrong is the
classic field bug: a value that looks plausible but is off by a factor of 65536,
or negative when it should not be.
"""

from __future__ import annotations

import struct

from app.config import DataType

# Word order for 32-bit values. Most devices send the high word first
# (big-endian), but plenty of meters do the opposite. Keeping it explicit here
# means switching device brands is a one-line change, not a debugging session.
WORD_ORDER_BIG_ENDIAN = True


def decode(words: list[int], data_type: DataType) -> int:
    """Decode consecutive 16-bit registers into a Python int."""
    if data_type == "bool":
        return int(bool(words[0]))

    if data_type in ("uint16", "int16"):
        if len(words) != 1:
            raise ValueError(f"{data_type} needs exactly 1 word, got {len(words)}")
        raw = words[0] & 0xFFFF
        if data_type == "int16":
            return struct.unpack(">h", struct.pack(">H", raw))[0]
        return raw

    if len(words) != 2:
        raise ValueError(f"{data_type} needs exactly 2 words, got {len(words)}")

    hi, lo = (words[0], words[1]) if WORD_ORDER_BIG_ENDIAN else (words[1], words[0])
    packed = struct.pack(">HH", hi & 0xFFFF, lo & 0xFFFF)
    fmt = ">I" if data_type == "uint32" else ">i"
    return struct.unpack(fmt, packed)[0]


def encode(value: int, data_type: DataType) -> list[int]:
    """Inverse of decode. Used by the simulator to build register banks."""
    if data_type == "bool":
        return [1 if value else 0]

    if data_type == "uint16":
        return [value & 0xFFFF]
    if data_type == "int16":
        return [struct.unpack(">H", struct.pack(">h", value))[0]]

    fmt = ">I" if data_type == "uint32" else ">i"
    hi, lo = struct.unpack(">HH", struct.pack(fmt, value))
    return [hi, lo] if WORD_ORDER_BIG_ENDIAN else [lo, hi]
