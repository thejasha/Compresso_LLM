import os
import random
import struct
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from compresso import expsplit

LINE = 64
N = 32
DUMPS = Path(
    os.environ.get("COMPRESSO_DUMPS", Path(__file__).resolve().parents[1] / "data" / "dumps")
)


def roundtrip(line: bytes, cfg=expsplit.CONFIG) -> int:
    payload, size_bits = expsplit.compress_line(line, cfg)
    assert len(payload) == -(-size_bits // 8)
    assert expsplit.decompress_line(payload, size_bits, cfg) == line
    return size_bits


def bf16(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0] >> 16


def pack16(values) -> bytes:
    return struct.pack(f"<{len(values)}H", *values)


def test_zero_line():
    # mode, base+delta (1 + 8 + 4, width 0), same sign (2), tz = 7 (3), no mantissas
    assert roundtrip(bytes(LINE)) == 1 + 1 + 8 + 4 + 2 + 3


def test_single_exponent_shared_sign():
    vals = [(0x7F << 7) | (i * 3 % 128) for i in range(N)]  # 1.0 .. 2.0, positive
    assert roundtrip(pack16(vals)) == 1 + 13 + 2 + 3 + N * 7


def test_base_delta_exponents():
    vals = [bf16(random.Random(i).uniform(-1, 1) * 2.0 ** -(i % 4)) for i in range(N)]
    signs = [v >> 15 for v in vals]
    exps = [(v >> 7) & 0xFF for v in vals]
    width = (max(exps) - min(exps)).bit_length()
    sign_bits = 2 if len(set(signs)) == 1 else 1 + N
    expected = 1 + 13 + N * width + sign_bits + 3 + N * 7
    assert roundtrip(pack16(vals)) <= expected


def test_dictionary_beats_wide_delta():
    # Zeros next to normal weights: delta width would be 7 bits, the dictionary needs 1.
    vals = [0 if i % 2 else (0x78 << 7) | (i + 1) for i in range(N)]
    dict_bits = 1 + 5 + 2 * 8 + N * 1
    assert roundtrip(pack16(vals)) == 1 + dict_bits + 2 + 3 + N * 7


def test_common_trailing_zeros_dropped():
    # 0..31 as bf16: exponents {0, 127..131} (dictionary of 6), and no value uses more
    # than the top 4 mantissa bits, so 3 low bits are dropped from every mantissa.
    vals = [bf16(float(i)) for i in range(N)]
    exp_bits = 1 + 5 + 6 * 8 + N * 3
    assert roundtrip(pack16(vals)) == 1 + exp_bits + 2 + 3 + N * 4


def test_random_line_falls_back_to_raw():
    for _ in range(50):
        assert roundtrip(os.urandom(LINE)) <= 1 + 8 * LINE


def test_raw_fallback_exact_size():
    rng = random.Random(0)
    line = bytes(rng.getrandbits(8) for _ in range(LINE))
    payload, bits = expsplit.compress_line(line)
    if payload[0] >> 7:
        assert bits == 1 + 8 * LINE


@pytest.mark.parametrize("fmt", [expsplit.BF16, expsplit.FP16, expsplit.FP32])
def test_formats_roundtrip(fmt):
    cfg = replace(expsplit.CONFIG, fmt=fmt)
    for line in (bytes(LINE), os.urandom(LINE), pack16([0x3C00 + i for i in range(N)])):
        roundtrip(line, cfg)


def test_fp16_ramp_is_small():
    cfg = replace(expsplit.CONFIG, fmt=expsplit.FP16)
    assert roundtrip(pack16([0x3C00 + i for i in range(N)]), cfg) < 8 * LINE


@settings(max_examples=500, deadline=None)
@given(st.binary(min_size=LINE, max_size=LINE))
def test_roundtrip_random(line):
    roundtrip(line)


@st.composite
def float_line(draw):
    """Weight-like bf16 lines: narrow exponent band, random mantissas, some zeros/repeats."""
    centre = draw(st.integers(1, 250))
    spread = draw(st.integers(0, 5))
    vals = []
    for _ in range(N):
        kind = draw(st.integers(0, 9))
        if kind == 0:
            vals.append(0)
        elif kind == 1 and vals:
            vals.append(vals[-1])
        else:
            s = draw(st.integers(0, 1))
            e = min(255, centre + draw(st.integers(0, spread)))
            vals.append((s << 15) | (e << 7) | draw(st.integers(0, 127)))
    return pack16(vals)


@settings(max_examples=500, deadline=None)
@given(float_line())
def test_roundtrip_structured(line):
    assert roundtrip(line) < 8 * LINE


def test_smooth_ramp_compresses():
    vals = [bf16(0.5 + i / 256) for i in range(N)]
    assert roundtrip(pack16(vals)) < 8 * LINE * 3 // 4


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


def test_wrong_length_rejected():
    with pytest.raises(ValueError):
        expsplit.compress_line(bytes(LINE - 2))


def test_trailing_bits_rejected():
    payload, bits = expsplit.compress_line(bytes(LINE))
    with pytest.raises(ValueError, match="unused"):
        expsplit.decompress_line(payload + b"\x00", bits + 8)
