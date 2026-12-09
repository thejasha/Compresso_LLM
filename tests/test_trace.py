"""Writeback trace I/O, dump diffing and synthetic traces (issue #6, #5 format)."""

import json
import os
import struct

import pytest

from compresso import trace
from compresso.trace import Writeback

LINE = 64


def test_record_layout_is_80_bytes_little_endian(tmp_path):
    p = tmp_path / "writebacks.bin"
    data = bytes(range(64))
    trace.write_writebacks(p, [Writeback(7, 0x1040, data)])
    raw = p.read_bytes()
    assert len(raw) == 80
    assert struct.unpack_from("<QQ", raw) == (7, 0x1040)
    assert raw[16:] == data


def test_read_back_and_chunking(tmp_path):
    p = tmp_path / "writebacks.bin"
    recs = [Writeback(i, 64 * i, os.urandom(64)) for i in range(50)]
    trace.write_writebacks(p, recs)
    for chunk in (1, 7, 1000):
        assert list(trace.iter_writebacks(p, chunk_records=chunk)) == recs


def test_bad_records_rejected(tmp_path):
    p = tmp_path / "writebacks.bin"
    p.write_bytes(bytes(81))
    with pytest.raises(ValueError, match="multiple of 80"):
        list(trace.iter_writebacks(p))
    with pytest.raises(ValueError, match="aligned"):
        trace.write_writebacks(p, [Writeback(0, 3, bytes(64))])
    with pytest.raises(ValueError, match="64 B"):
        trace.write_writebacks(p, [Writeback(0, 0, bytes(10))])


def test_trace_dir_round_trip(tmp_path):
    snap = os.urandom(4096)
    recs = [Writeback(1, 128, bytes(64))]
    d = trace.write_trace(tmp_path / "t", snap, recs, {"workload": "unit"})
    t = trace.load_trace(d)
    assert t.snapshot.read_bytes() == snap
    assert list(trace.iter_writebacks(t.writebacks)) == recs
    assert t.info["workload"] == "unit" and t.base == 0


def test_snapshot_base_from_trace_json(tmp_path):
    d = trace.write_trace(tmp_path / "t", bytes(4096), [], {"snapshot_base": 0x10000})
    assert trace.load_trace(d).base == 0x10000


def test_load_trace_missing_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        trace.load_trace(tmp_path)


def test_diff_dumps_emits_changed_lines_in_address_order(tmp_path):
    d0 = bytearray(4 * LINE)
    d1 = bytearray(d0)
    d1[3 * LINE] = 1  # line 3
    d1[LINE + 5] = 9  # line 1
    d2 = bytearray(d1) + bytearray(b"\x07" * LINE)  # grows by one line (line 4)
    d2[0] = 2  # line 0
    paths = []
    for i, d in enumerate((d0, d1, d2)):
        p = tmp_path / f"d{i}.bin"
        p.write_bytes(bytes(d))
        paths.append(p)

    out = trace.build_trace_from_dumps(paths, tmp_path / "tr")
    t = trace.load_trace(out)
    assert t.snapshot.read_bytes() == bytes(d0)
    recs = list(trace.iter_writebacks(t.writebacks))
    assert [(r.cycle, r.addr) for r in recs] == [(1, 64), (1, 192), (2, 0), (2, 256)]
    assert recs[0].data == bytes(d1[LINE : 2 * LINE])
    assert recs[3].data == b"\x07" * LINE
    info = json.loads((out / "trace.json").read_text())
    assert info["source"].startswith("diff of 3 dumps")


def test_synthetic_zero_then_incompressible():
    snap, recs = trace.zero_then_incompressible(pages=2, seed=1)
    assert snap == bytes(2 * 4096)
    assert len(recs) == 128
    assert [r.addr for r in recs] == [64 * i for i in range(128)]  # line by line, page by page
    assert [r.cycle for r in recs] == list(range(1, 129))
    assert all(any(r.data) for r in recs)


def test_synthetic_becoming_compressible():
    snap, recs = trace.becoming_compressible(pages=1, seed=1)
    assert len(snap) == 4096 and any(snap)
    assert len(recs) == 64
    assert all(r.data == bytes(64) for r in recs)


def test_synthetic_random_rewrites():
    snap, recs = trace.random_rewrites(pages=2, writes=100, seed=1)
    assert len(snap) == 8192 and len(recs) == 100
    assert all(r.addr % 64 == 0 and r.addr < 8192 for r in recs)
    assert trace.random_rewrites(pages=2, writes=100, seed=1) == (snap, recs)  # deterministic
