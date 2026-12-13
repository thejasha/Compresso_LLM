import os
import struct

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from compresso import bdi

LINE = 64


def roundtrip(line: bytes) -> tuple[str, int]:
    payload, size_bits = bdi.compress_line(line)
    assert len(payload) == -(-size_bits // 8)
    assert bdi.decompress_line(payload, size_bits, len(line)) == line
    return bdi.encoding_of(payload, size_bits), size_bits


def pack(fmt: str, values) -> bytes:
    return struct.pack("<" + fmt * len(values), *values)


@pytest.mark.parametrize(
    "line, name, bits",
    [
        (bytes(LINE), "zeros", 4),
        (pack("Q", [0xDEADBEEF_CAFEF00D] * 8), "repeat8", 4 + 64),
        (pack("Q", [0x7FFF_0000_1000 + 8 * i for i in range(8)]), "base8-d1", 4 + 64 + 8 * 9),
        (pack("Q", [0x7FFF_0000_1000 + 1000 * i for i in range(8)]), "base8-d2", 4 + 64 + 8 * 17),
        (pack("Q", [0x7FFF_0000_0000 + 10**6 * i for i in range(8)]), "base8-d4", 4 + 64 + 8 * 33),
        (pack("I", [0x4000_0000 + i for i in range(16)]), "base4-d1", 4 + 32 + 16 * 9),
        (pack("I", [0x4000_0000 + 300 * i for i in range(16)]), "base4-d2", 4 + 32 + 16 * 17),
        (pack("H", [0x3C00 + i for i in range(32)]), "base2-d1", 4 + 16 + 32 * 9),
    ],
)
def test_encoding_picked(line, name, bits):
    assert roundtrip(line) == (name, bits)


def test_random_line_is_uncompressed():
    line = os.urandom(LINE)
    name, bits = roundtrip(line)
    assert bits <= 4 + 8 * LINE
    if name == "uncompressed":
        assert bits == 4 + 8 * LINE


def test_implicit_zero_base_mixes_small_and_big_values():
    vals = [0x7FFF_0000_1000, 3, 0x7FFF_0000_1010, 0, 1, 0x7FFF_0000_1020, 7, 0x7FFF_0000_0FF0]
    assert roundtrip(pack("Q", vals)) == ("base8-d1", 4 + 64 + 8 * 9)


def test_negative_deltas_and_wraparound():
    vals = [0xFFFF_FFFF_FFFF_FF00 + d for d in (0, -5, 100, -128, 127, 3, -1, 50)]
    assert roundtrip(pack("Q", [v & (2**64 - 1) for v in vals]))[0] == "base8-d1"
    assert roundtrip(pack("q", list(range(-1, -9, -1))))[0] == "base8-d1"


def test_delta_just_outside_range_falls_to_wider_delta():
    # Big high half so base4 can't take the line and undercut base8-d2.
    vals = [0x1234_5678_9ABC_0000 + d for d in (0, 127, -128, 128)]
    assert roundtrip(pack("Q", vals * 2))[0] == "base8-d2"


def test_smallest_encoding_wins():
    line = pack("Q", list(range(8)))
    sizes = {
        bdi.encoding_of(w.to_bytes(), w.bit_length): w.bit_length for w in bdi._encodings(line)
    }
    assert set(sizes) >= {"base8-d1", "base4-d1", "base2-d1", "uncompressed"}
    assert roundtrip(line)[1] == min(sizes.values())


def test_never_bigger_than_uncompressed_plus_id():
    for _ in range(50):
        assert bdi.compress_line(os.urandom(LINE))[1] <= 4 + 8 * LINE


@settings(max_examples=500, deadline=None)
@given(st.binary(min_size=LINE, max_size=LINE))
def test_roundtrip_random(line):
    roundtrip(line)


@st.composite
def structured_line(draw):
    width = draw(st.sampled_from([2, 4, 8]))
    bits = width * 8
    base = draw(st.integers(0, 2**bits - 1))
    spread = draw(st.sampled_from([2**7, 2**15, 2**31, 2**63]))
    vals = []
    for _ in range(LINE // width):
        if draw(st.booleans()):
            v = base + draw(st.integers(-spread, spread - 1))
        else:
            v = draw(st.integers(-128, 127))
        vals.append(v & (2**bits - 1))
    return b"".join(v.to_bytes(width, "little") for v in vals)


@settings(max_examples=500, deadline=None)
@given(structured_line())
def test_roundtrip_structured(line):
    roundtrip(line)


@pytest.mark.parametrize("n", [8, 32, 128])
def test_other_line_sizes(n):
    for line in (bytes(n), os.urandom(n), pack("H", [0x3C00 + i for i in range(n // 2)])):
        roundtrip(line)


def test_empty_line_rejected():
    with pytest.raises(ValueError):
        bdi.compress_line(b"")


def test_unknown_encoding_id_rejected():
    with pytest.raises(ValueError, match="unknown"):
        bdi.decompress_line(bytes([0xE0]), 4)


def test_trailing_bits_rejected():
    payload, bits = bdi.compress_line(bytes(LINE))
    with pytest.raises(ValueError, match="unused"):
        bdi.decompress_line(payload + b"\x00", bits + 8)
