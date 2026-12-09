import os
import random
import struct
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from compresso import fpxor
from compresso.bitstream import BitWriter

LINE = 64
N = 32
DUMPS = Path(
    os.environ.get("COMPRESSO_DUMPS", Path(__file__).resolve().parents[1] / "data" / "dumps")
)


def roundtrip(line: bytes, cfg=fpxor.CONFIG) -> int:
    payload, size_bits = fpxor.compress_line(line, cfg)
    assert len(payload) == -(-size_bits // 8)
    assert fpxor.decompress_line(payload, size_bits, cfg) == line
    return size_bits


def bf16(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0] >> 16


def pack16(values) -> bytes:
    return struct.pack(f"<{len(values)}H", *values)


def test_zero_line():
    assert roundtrip(bytes(LINE)) == 1 + 16 + (N - 1)


def test_repeated_value():
    assert roundtrip(pack16([bf16(-0.123)] * N)) == 1 + 16 + (N - 1)


def test_new_window_then_reuse():
    # XORs 0x0001, 0x0001, 0x0001...: one new window (lz 15, len 1), then reuses.
    vals = [0x3C00 | (i & 1) for i in range(N)]
    new = 2 + 4 + 4 + 1
    reuse = 2 + 1
    assert roundtrip(pack16(vals)) == 1 + 16 + new + (N - 2) * reuse


def test_xor_outside_window_opens_new_one():
    vals = [0x3C00, 0x3C01, 0x3C00, 0x3D00]  # XORs 0x0001, 0x0001, 0x0100
    line = pack16(vals + [0x3D00] * (N - 4))
    assert roundtrip(line) == 1 + 16 + 11 + 3 + (2 + 8 + 1) + (N - 4)


def test_full_width_xor_fits():
    vals = [0x0000] + [0xFFFF] * (N - 1)  # lz 0, len 16 is stored as 15
    assert roundtrip(pack16(vals)) == 1 + 16 + (2 + 8 + 16) + (N - 2)


def test_random_line_falls_back_to_raw():
    for _ in range(50):
        assert roundtrip(os.urandom(LINE)) <= 1 + 8 * LINE


def test_smooth_ramp_compresses():
    vals = [bf16(0.5 + i / 256) for i in range(N)]
    assert roundtrip(pack16(vals)) < 8 * LINE // 2


@pytest.mark.parametrize("word_bits", [8, 16, 32, 64])
def test_word_sizes(word_bits):
    cfg = replace(fpxor.CONFIG, word_bits=word_bits)
    doubles = struct.pack("<8d", *[1.0 + i / 1024 for i in range(8)])
    for line in (bytes(LINE), os.urandom(LINE), doubles):
        roundtrip(line, cfg)


def test_doubles_like_gorilla():
    cfg = replace(fpxor.CONFIG, word_bits=64)
    line = struct.pack("<8d", *([12.0] * 3 + [24.0] * 5))
    # 12.0 ^ 24.0 = one set bit in the exponent: lz 11, len 1
    assert roundtrip(line, cfg) == 1 + 64 + 2 + (2 + 6 + 6 + 1) + 4


@settings(max_examples=500, deadline=None)
@given(st.binary(min_size=LINE, max_size=LINE))
def test_roundtrip_random(line):
    roundtrip(line)


@st.composite
def float_line(draw):
    """bf16 lines: narrow exponent band, random mantissas, some zeros/repeats."""
    centre = draw(st.integers(1, 250))
    spread = draw(st.integers(0, 5))
    mbits = draw(st.integers(0, 7))
    vals = []
    for _ in range(N):
        kind = draw(st.integers(0, 9))
        if kind == 0:
            vals.append(0)
        elif kind < 3 and vals:
            vals.append(vals[-1])
        else:
            s = draw(st.integers(0, 1))
            e = min(255, centre + draw(st.integers(0, spread)))
            m = draw(st.integers(0, (1 << mbits) - 1)) << (7 - mbits)
            vals.append((s << 15) | (e << 7) | m)
    return pack16(vals)


@settings(max_examples=500, deadline=None)
@given(float_line())
def test_roundtrip_structured(line):
    assert roundtrip(line) <= 1 + 8 * LINE


@pytest.mark.skipif(not DUMPS.is_dir(), reason="no LLM dumps in data/dumps")
def test_roundtrip_llm_dump_sample():
    rng = random.Random(12)
    dumps = sorted(DUMPS.glob("*.bin"))
    if not dumps:
        pytest.skip("no LLM dumps in data/dumps")
    for path in dumps:
        n_lines = path.stat().st_size // LINE
        with open(path, "rb") as f:
            for _ in range(2000):
                f.seek(rng.randrange(n_lines) * LINE)
                roundtrip(f.read(LINE))


def test_window_reuse_before_set_rejected():
    w = BitWriter()
    w.write(0, 1)
    w.write(0x3C00, 16)
    w.write(0b10, 2)
    with pytest.raises(ValueError, match="window"):
        fpxor.decompress_line(w.to_bytes(), w.bit_length)


def test_wrong_length_rejected():
    with pytest.raises(ValueError):
        fpxor.compress_line(bytes(LINE - 2))


def test_trailing_bits_rejected():
    payload, bits = fpxor.compress_line(bytes(LINE))
    with pytest.raises(ValueError, match="unused"):
        fpxor.decompress_line(payload + b"\x00", bits + 8)
