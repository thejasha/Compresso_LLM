import os
import random
import struct
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from compresso import exphuff
from compresso.bitstream import BitReader, BitWriter

LINE = 64
N = 32
DUMPS = Path(
    os.environ.get("COMPRESSO_DUMPS", Path(__file__).resolve().parents[1] / "data" / "dumps")
)


def roundtrip(line: bytes, cfg=exphuff.CONFIG) -> int:
    payload, size_bits = exphuff.compress_line(line, cfg)
    assert len(payload) == -(-size_bits // 8)
    assert exphuff.decompress_line(payload, size_bits, cfg) == line
    return size_bits


def pack16(values) -> bytes:
    return struct.pack(f"<{len(values)}H", *values)


def is_prefix_free(codes) -> bool:
    words = sorted(format(c, f"0{n}b") for c, n in codes.values())
    return all(not b.startswith(a) for a, b in pairwise(words))


# ---------------------------------------------------------------------------
# Table construction
# ---------------------------------------------------------------------------


def test_lengths_follow_counts():
    t = exphuff.HuffTable.build({120: 8, 121: 4, 122: 2, 123: 1}, 8, n_symbols=4)
    lengths = {s: n for s, (_, n) in t.codes.items()}
    # escape gets a count of 1 when nothing is escaped
    assert lengths == {120: 1, 121: 2, 122: 3, 123: 4, exphuff.ESC: 4}
    assert is_prefix_free(t.codes)


def test_canonical_codes():
    t = exphuff.HuffTable.build({1: 4, 2: 2, 3: 1}, 8, n_symbols=3)
    # lengths 1, 2, 3, 3 -> canonical 0, 10, 110, 111 (ESC = -1 sorts first at a tie)
    assert t.codes == {1: (0b0, 1), 2: (0b10, 2), exphuff.ESC: (0b110, 3), 3: (0b111, 3)}


def test_rare_exponents_go_to_escape():
    counts = {e: 1000 - e for e in range(40)}
    t = exphuff.HuffTable.build(counts, 8, n_symbols=8)
    assert set(t.codes) == set(range(8)) | {exphuff.ESC}
    w = BitWriter()
    t.encode(w, 39)
    esc_len = t.codes[exphuff.ESC][1]
    assert w.bit_length == esc_len + 8
    assert t.decode(BitReader(w.to_bytes(), w.bit_length)) == 39


def test_max_len_is_enforced():
    counts = {e: 2**e for e in range(30)}  # unlimited Huffman would go 30 deep
    t = exphuff.HuffTable.build(counts, 8, n_symbols=30, max_len=8)
    assert max(n for _, n in t.codes.values()) <= 8
    assert is_prefix_free(t.codes)


def test_single_symbol_table():
    t = exphuff.HuffTable.build({}, 8)
    assert t.codes == {exphuff.ESC: (0, 1)}


def test_table_bits():
    t = exphuff.HuffTable.build({1: 4, 2: 2, 3: 1}, 8, n_symbols=3)
    assert t.table_bits == 3 * 8 + 4 * 2


@pytest.mark.parametrize("dtype", ["bf16", "fp16", "fp32"])
@pytest.mark.parametrize("kind", ["all", "weight", "kv", "activation", "nope"])
def test_shipped_tables(dtype, kind):
    cfg = exphuff.config_for(dtype, kind)
    assert len(cfg.table.codes) <= 32
    assert max(n for _, n in cfg.table.codes.values()) <= 12
    assert is_prefix_free(cfg.table.codes)


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------


def test_line_size_matches_code_lengths():
    t = exphuff.CONFIG.table
    vals = [(i % 2) << 15 | (exp << 7) | i for i, exp in enumerate([120, 121, 122, 0] * 8)]
    exp_bits = sum(
        t.codes[e][1] if e in t.codes else t.codes[exphuff.ESC][1] + 8
        for e in [120, 121, 122, 0] * 8
    )
    assert roundtrip(pack16(vals)) == 1 + exp_bits + N * 8


def test_weight_like_line_beats_raw():
    rng = random.Random(1)
    vals = [
        rng.getrandbits(1) << 15 | rng.choice([119, 120, 121, 122]) << 7 | rng.getrandbits(7)
        for _ in range(N)
    ]
    assert roundtrip(pack16(vals)) < 1 + N * 8 + N * 4


def test_random_line_falls_back_to_raw():
    for _ in range(50):
        assert roundtrip(os.urandom(LINE)) <= 1 + 8 * LINE


@pytest.mark.parametrize("dtype", ["bf16", "fp16", "fp32"])
def test_formats_roundtrip(dtype):
    cfg = exphuff.config_for(dtype, "weight")
    for line in (bytes(LINE), os.urandom(LINE), pack16([0x3C00 + i for i in range(N)])):
        roundtrip(line, cfg)


def test_table_format_mismatch_rejected():
    with pytest.raises(ValueError, match="exponent width"):
        replace(exphuff.CONFIG, fmt=exphuff.FP16)


@settings(max_examples=500, deadline=None)
@given(st.binary(min_size=LINE, max_size=LINE))
def test_roundtrip_random(line):
    roundtrip(line)


@st.composite
def float_line(draw):
    """bf16 lines: narrow exponent band (sometimes far from the trained one), zeros, repeats."""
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
    assert roundtrip(line) <= 1 + 8 * LINE


def test_smooth_ramp_roundtrips():
    vals = [struct.unpack("<I", struct.pack("<f", 0.01 + i / 4096))[0] >> 16 for i in range(N)]
    roundtrip(pack16(vals))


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
        exphuff.compress_line(bytes(LINE - 2))


def test_trailing_bits_rejected():
    payload, bits = exphuff.compress_line(bytes(LINE))
    with pytest.raises(ValueError, match="unused"):
        exphuff.decompress_line(payload + b"\x00", bits + 8)
