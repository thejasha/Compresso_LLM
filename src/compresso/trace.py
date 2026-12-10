"""Writeback traces for the dynamic model (issue #6): read, write, build, synthesize.

A trace directory (format agreed in #5) holds:

  snapshot.bin    memory at trace start, raw 64 B lines like any dump
  writebacks.bin  one 80 B record per LLC writeback, little-endian:
                  u64 cycle, u64 phys_addr (64 B aligned), 64 B new data
  trace.json      simulator / workload info. `"initial_memory": "zeros"`
                  means there is no snapshot.bin: memory starts all zero
                  (gem5 windows from instruction 0). Optional key `snapshot_base`
                  (default 0): the physical address of snapshot.bin's first byte.
  reads.bin       optional: one 16 B record per LLC read miss to memory,
                  little-endian u64 cycle, u64 phys_addr. Without it only
                  writebacks are replayed (no read-side split accesses or
                  metadata lookups; Fig. 6 needs it for its denominator).

Until simulator traces exist, `build_trace_from_dumps` diffs successive LLM
dumps into writebacks (changed lines, address order, cycle = dump index), and
`zero_then_incompressible` / `becoming_compressible` make synthetic traces.
Everything streams: no file is loaded whole.
"""

from __future__ import annotations

import itertools
import json
import mmap
import random
import shutil
import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from compresso.dump import iter_lines

LINE_BYTES = 64
RECORD = struct.Struct("<QQ")  # cycle, phys_addr; followed by 64 B of data
RECORD_BYTES = RECORD.size + LINE_BYTES  # 80


@dataclass(frozen=True)
class Writeback:
    cycle: int
    addr: int  # physical address, 64 B aligned
    data: bytes  # the new 64 B line


@dataclass(frozen=True)
class Read:
    cycle: int
    addr: int  # physical address, 64 B aligned


@dataclass
class Trace:
    """Paths and info of one trace directory."""

    snapshot: Path | None  # None: memory starts all zero
    writebacks: Path
    info: dict = field(default_factory=dict)
    reads: Path | None = None  # reads.bin, if the trace has one

    @property
    def base(self) -> int:
        """Physical address of the first snapshot byte."""
        return int(self.info.get("snapshot_base", 0))


def iter_writebacks(path: str | Path, chunk_records: int = 1 << 14) -> Iterator[Writeback]:
    """Yield every record of a writebacks.bin, memory-mapped one chunk at a time."""
    size = Path(path).stat().st_size
    if size % RECORD_BYTES:
        raise ValueError(f"{path}: size {size} is not a multiple of {RECORD_BYTES} B records")
    if size == 0:
        return
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        chunk = chunk_records * RECORD_BYTES
        for start in range(0, size, chunk):
            buf = mm[start : min(start + chunk, size)]
            for i in range(0, len(buf), RECORD_BYTES):
                cycle, addr = RECORD.unpack_from(buf, i)
                yield Writeback(cycle, addr, buf[i + RECORD.size : i + RECORD_BYTES])


def write_writebacks(path: str | Path, records: Iterable[Writeback]) -> int:
    """Write records in the #5 format; returns how many were written."""
    n = 0
    with open(path, "wb") as f:
        for r in records:
            if r.addr % LINE_BYTES:
                raise ValueError(f"writeback address {r.addr:#x} is not 64 B aligned")
            if len(r.data) != LINE_BYTES:
                raise ValueError(f"writeback data must be 64 B, got {len(r.data)}")
            f.write(RECORD.pack(r.cycle, r.addr) + r.data)
            n += 1
    return n


def iter_reads(path: str | Path, chunk_records: int = 1 << 16) -> Iterator[Read]:
    """Yield every record of a reads.bin (u64 cycle, u64 phys_addr)."""
    size = Path(path).stat().st_size
    if size % RECORD.size:
        raise ValueError(f"{path}: size {size} is not a multiple of {RECORD.size} B records")
    if size == 0:
        return
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        chunk = chunk_records * RECORD.size
        for start in range(0, size, chunk):
            buf = mm[start : min(start + chunk, size)]
            for cycle, addr in RECORD.iter_unpack(buf):
                yield Read(cycle, addr)


def write_reads(path: str | Path, records: Iterable[Read]) -> int:
    """Write read records (u64 cycle, u64 phys_addr); returns how many were written."""
    n = 0
    with open(path, "wb") as f:
        for r in records:
            if r.addr % LINE_BYTES:
                raise ValueError(f"read address {r.addr:#x} is not 64 B aligned")
            f.write(RECORD.pack(r.cycle, r.addr))
            n += 1
    return n


def load_trace(directory: str | Path) -> Trace:
    d = Path(directory)
    snap, wbs = d / "snapshot.bin", d / "writebacks.bin"
    info_path = d / "trace.json"
    info = json.loads(info_path.read_text()) if info_path.is_file() else {}
    if not snap.is_file() and info.get("initial_memory") == "zeros":
        snap = None
    for p in (snap, wbs):
        if p is not None and not p.is_file():
            raise FileNotFoundError(f"trace file missing: {p}")
    reads = d / "reads.bin"
    return Trace(snap, wbs, info, reads if reads.is_file() else None)


def write_trace(
    directory: str | Path,
    snapshot: bytes | str | Path,
    records: Iterable[Writeback],
    info: dict | None = None,
) -> Path:
    """Write a trace directory. `snapshot` is the bytes, or a dump file to copy."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    if isinstance(snapshot, (str, Path)):
        shutil.copyfile(snapshot, d / "snapshot.bin")
    else:
        (d / "snapshot.bin").write_bytes(snapshot)
    n = write_writebacks(d / "writebacks.bin", records)
    (d / "trace.json").write_text(json.dumps({**(info or {}), "writebacks": n}, indent=2))
    return d


def diff_dumps(old: str | Path, new: str | Path, cycle: int) -> Iterator[Writeback]:
    """Writebacks turning dump `old` into dump `new`: every changed line, in address order.

    Lines past the end of `old` count as zero, so a dump that grew yields its
    new non-zero lines. The order inside one interval is unknown, so address
    order it is; there is no LLC filtering (each changed line is one writeback).
    """
    old_lines = iter_lines(old, LINE_BYTES)
    zero = bytes(LINE_BYTES)
    for (offset, line), prev in itertools.zip_longest(
        iter_lines(new, LINE_BYTES), old_lines, fillvalue=(None, zero)
    ):
        if offset is None:  # `new` is shorter: lines it dropped aren't writebacks
            break
        if line != prev[1]:
            yield Writeback(cycle, offset, line)


def build_trace_from_dumps(dumps: list[str | Path], directory: str | Path) -> Path:
    """Trace from successive dumps of one process: snapshot = dumps[0], then diffs.

    The writebacks between dumps[k-1] and dumps[k] get cycle k.
    """
    if len(dumps) < 2:
        raise ValueError("need at least 2 dumps to diff")
    records = itertools.chain.from_iterable(
        diff_dumps(a, b, k) for k, (a, b) in enumerate(itertools.pairwise(dumps), start=1)
    )
    info = {"source": f"diff of {len(dumps)} dumps", "dumps": [str(p) for p in dumps]}
    return write_trace(directory, dumps[0], records, info)


# ---------------------------------------------------------------------------
# Synthetic traces (tests and demos)
# ---------------------------------------------------------------------------


def zero_then_incompressible(pages: int = 4, seed: int = 0) -> tuple[bytes, list[Writeback]]:
    """§IV-B2's example: zeroed pages, then random data written line by line."""
    rng = random.Random(seed)
    recs = [
        Writeback(i + 1, i * LINE_BYTES, rng.randbytes(LINE_BYTES))
        for i in range(pages * 64)
    ]
    return bytes(pages * 4096), recs


def _ramp_line(rng: random.Random, noise: int = 1) -> bytes:
    """Ascending 16-bit words: 8 B bin with noise=1, 32 B bin with a little noise (4-64)."""
    s = rng.randrange(1 << 16)
    words = ((s + i + rng.randrange(noise)) & 0xFFFF for i in range(LINE_BYTES // 2))
    return b"".join(w.to_bytes(2, "little") for w in words)


def random_rewrites(
    pages: int = 16, writes: int = 2048, seed: int = 0, p_raw: float = 0.3
) -> tuple[bytes, list[Writeback]]:
    """Compressible pages (8 B lines) rewritten at random: each write is 64 B-bin
    noise with probability p_raw, else a 32 B-bin or 8 B-bin line. Overflows land
    in the middle of pages, where the naive baseline has to move the lines after them.
    """
    rng = random.Random(seed)
    snap = b"".join(_ramp_line(rng) for _ in range(pages * 64))
    recs = []
    for i in range(writes):
        r = rng.random()
        if r < p_raw:
            data = rng.randbytes(LINE_BYTES)
        elif r < (1 + p_raw) / 2:
            data = _ramp_line(rng, noise=16)
        else:
            data = _ramp_line(rng)
        recs.append(Writeback(i + 1, rng.randrange(pages * 64) * LINE_BYTES, data))
    return snap, recs


def becoming_compressible(pages: int = 4, seed: int = 0) -> tuple[bytes, list[Writeback]]:
    """Random pages whose lines are then zeroed, line by line (they should repack)."""
    rng = random.Random(seed)
    recs = [Writeback(i + 1, i * LINE_BYTES, bytes(LINE_BYTES)) for i in range(pages * 64)]
    return rng.randbytes(pages * 4096), recs
