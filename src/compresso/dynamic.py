"""Dynamic model: overflows, inflation room, predictor, repacking (issue #6).

Loads a snapshot into the static page model (#2), then replays LLC writebacks
(trace format in trace.py / #5) and counts the extra memory accesses
Compresso's data-movement optimisations save (§IV, Fig. 4 / Fig. 6).

Usage:
  python -m compresso.dynamic TRACE_DIR [--fig6] [--no-predictor ...] [--out results/]
  python -m compresso.dynamic --build-trace D0.bin D1.bin ... --out data/traces/NAME/

Writeback handling, in order (each optimisation is a DynamicConfig switch):
  1. Compress the new line and bin it (0/8/32/64 B).
  2. Raw page, inflated line (64 B slot), or new size <= its slot: write in
     place. Smaller than the line's previous data = line underflow (local -1).
  3. Bigger = line overflow (local +1, 2-bit saturating), then the first that applies:
     a. predictor: local >= 2 and global >= 4 -> store the page raw at 4 KB;
     b. inflation room: 64 B free and < 17 inflated -> line stored raw at the end;
     c. expansion: page < 4 KB and < 17 inflated -> one more 512 B chunk, then (b);
     d. otherwise recompress the page from its lines' current sizes. Growing to a
        bigger size is a page overflow (global +1, 3-bit saturating).
     With the inflation room off (naive baseline) the line grows in place and
     every line after it moves; if the page no longer fits, (d).
  4. Repacking: when a page's entry is evicted from the LRU metadata cache,
     recompress it if that frees at least one chunk (page underflow, global -1).

Reads (optional reads.bin) look up the page's metadata and pay for split lines.
Every metadata-cache miss costs one access (fetching the 64 B entry); with
md_half_entries an uncompressed page's entry takes 32 B, so twice as many fit
(§IV-B5). Fig. 6 (`fig6`) runs the paper's steps on two bars (8 fixed-chunk
page sizes, 4 variable sizes); Fig. 7 compares the final compression ratio
with and without repacking against an ideal fresh repack of the final data.

Costs are counted in 64 B memory accesses on top of the writeback itself:
  - split access: an in-place write to a LinePack slot that crosses 64 B: +1
  - line move (naive): the bytes after the line are read and written: 2 x blocks
  - page move (recompress, repack, predictor -> raw): read the old bytes, write
    the new ones, each rounded up to whole 64 B blocks; a raw page writes 64.
  - inflating a line or expanding the room: 0 (the line write is the writeback).
  - metadata-cache miss: +1 (md_accesses; counted apart from data movement).
Percentages are per memory access of an uncompressed system (writebacks + reads).
Choices where the paper is silent are documented in notes/compresso.md.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import sys
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from compresso import bpc, page, trace
from compresso.page import COMPRESSO_PAGE, PageConfig

ACCESS = 64  # bytes per memory access


def _blocks(n: int) -> int:
    return -(-n // ACCESS)


@dataclass(frozen=True)
class DynamicConfig:
    # Optimisations (§IV-B). All on = Compresso; all off = naive baseline.
    inflation_room: bool = True  # overflowed lines go raw at the end of the page (Fig. 5a)
    predictor: bool = True  # page-overflow predictor (Fig. 5b)
    expansion: bool = True  # +1 chunk of inflation room instead of recompressing (Fig. 5c)
    repacking: bool = True  # recompress on metadata-cache eviction (§IV-B4)

    max_inflated: int = 17  # inflation pointers in the 64 B metadata entry

    # Line bins / page sizes for this model (None: the bpc / page config's own).
    # Lets one replay compare 0/22/44/64 with 0/8/32/64, or 8 with 4 page sizes.
    bins: tuple[int, ...] | None = None
    page_sizes: tuple[int, ...] | None = None

    # Metadata cache optimisation (§IV-B5): uncompressed pages cache only the
    # first 32 B of their entry (control + MPFNs), so two fit in one way.
    md_half_entries: bool = False

    # Metadata cache, only used as the repacking trigger and as the home of the
    # local predictor counters. Paper: 96 KB of 64 B entries, 8-way.
    md_cache_entries: int = 96 * 1024 // 64
    md_cache_ways: int = 8


COMPRESSO_DYNAMIC = DynamicConfig(md_half_entries=True)
NAIVE = DynamicConfig(inflation_room=False, predictor=False, expansion=False, repacking=False)

PRIOR_BINS = (0, 22, 44, 64)  # prior work's line sizes (§IV-B1)
ALIGNED_BINS = (0, 8, 32, 64)  # Compresso's alignment-friendly sizes


def fig6_steps(base: DynamicConfig = COMPRESSO_DYNAMIC) -> list[tuple[str, str, DynamicConfig]]:
    """(bar, step, config) for Fig. 6, then the two Fig. 7 runs.

    Fig. 6 baseline: a competitive LinePack system with an inflation room and
    0/22/44/64 bins. The optimisations are added one at a time, on two bars:
    Compresso's 8 fixed-size-chunk page sizes, and 4 variable sizes (no
    expansion: it needs fixed chunks). Repacking isn't a Fig. 6 step; Fig. 7
    shows the compression it wins back (final config with / without it).
    `base` supplies the metadata cache size and ways.
    """
    b = replace(base, inflation_room=True, predictor=False, expansion=False, repacking=False,
                md_half_entries=False, bins=PRIOR_BINS)  # fmt: skip
    out = []
    for bar, sizes in (("8 sizes", None), ("4 sizes", page.PAGE_SIZES_4)):
        c = replace(b, page_sizes=sizes)
        steps = [("baseline", c)]
        c = replace(c, bins=ALIGNED_BINS)
        steps.append(("+aligned_bins", c))
        c = replace(c, predictor=True)
        steps.append(("+predictor", c))
        if sizes is None:
            c = replace(c, expansion=True)
            steps.append(("+expansion", c))
        c = replace(c, md_half_entries=True)
        steps.append(("+md_cache_opt", c))
        out += [(bar, name, cfg) for name, cfg in steps]
    final = out[4][2]  # 8 sizes, every Fig. 6 optimisation
    out += [("Fig. 7", "no repacking", final), ("Fig. 7", "repacking", replace(final, repacking=True))]
    return out


class MetadataCache:
    """Set-associative LRU cache of metadata entries with a byte budget per set.

    A set holds `ways` x 64 B. An entry costs 64 B, or 32 B for an uncompressed
    page with the half-entry optimisation, so a set can hold up to 2 x ways
    entries. access() returns the pages evicted to make room (LRU first).
    """

    def __init__(self, entries: int = 1536, ways: int = 8, entry_bytes: int = ACCESS):
        if entries < 1 or ways < 1 or entries % ways:
            raise ValueError(f"metadata cache: {entries} entries must be a multiple of {ways} ways")
        self.n_sets, self.ways = entries // ways, ways
        self.set_bytes = ways * entry_bytes
        self.sets: list[OrderedDict[int, int]] = [OrderedDict() for _ in range(self.n_sets)]
        self.used = [0] * self.n_sets
        self.hits = self.misses = 0

    def access(self, page_no: int, cost: int = ACCESS) -> list[int]:
        i = page_no % self.n_sets
        s = self.sets[i]
        if page_no in s:
            self.hits += 1
            self.used[i] += cost - s[page_no]
            s.move_to_end(page_no)
        else:
            self.misses += 1
            self.used[i] += cost
        s[page_no] = cost
        evicted = []
        while self.used[i] > self.set_bytes:
            p, c = s.popitem(last=False)  # never page_no: it is the most recent
            self.used[i] -= c
            evicted.append(p)
        return evicted


@dataclass
class PageState:
    """One page in machine memory, plus its metadata-cache predictor state."""

    slots: bytearray  # LinePack slot of each line (bytes); 64 each when raw
    cur: bytearray  # binned size of each line's current data
    size: int  # bytes allocated; 0 = zero page
    compressed: bool = True
    inflated: list[int] = field(default_factory=list)  # lines in the inflation room
    local: int = 0  # 2-bit local predictor counter
    predicted: bool = False  # made raw by the predictor, outcome not decided yet
    pred_hit: bool = False  # a later write would have overflowed the old layout
    shadow: bytes = b""  # each line's room before the predictor made the page raw

    @property
    def packed(self) -> int:
        return sum(self.slots)

    @property
    def used(self) -> int:
        return self.packed + ACCESS * len(self.inflated)

    @property
    def free(self) -> int:
        return self.size - self.used

    def room(self, line: int) -> int:
        """Bytes line `line` may take without moving."""
        return ACCESS if line in self.inflated else self.slots[line]


@dataclass
class DynamicStats:
    writebacks: int = 0
    reads: int = 0
    line_overflows: int = 0
    line_underflows: int = 0
    inflated_lines: int = 0  # lines put into an inflation room
    expansions: int = 0  # inflation room grown by one chunk
    recompressions: int = 0  # overflow-driven repacks of the whole page
    page_overflows: int = 0  # recompressions that grew the page
    page_underflows: int = 0  # recompressions / repacks that shrank it
    raw_conversions: int = 0  # predictor stored a page raw
    repacks: int = 0  # eviction-triggered repacks
    split_accesses: int = 0
    line_move_accesses: int = 0
    page_move_accesses: int = 0
    predictor_tp: int = 0
    predictor_fp: int = 0
    predictor_fn: int = 0
    md_hits: int = 0
    md_misses: int = 0
    md_evictions: int = 0
    md_accesses: int = 0  # metadata-cache misses, 1 access each
    ratio_start: float = 0.0
    ratio_end: float = 0.0
    ratio_ideal: float = 0.0  # every page freshly repacked from its final data (Fig. 7)
    ratio_series: list[tuple[int, int, float]] = field(default_factory=list)  # (wb, cycle, ratio)

    @property
    def accesses(self) -> int:
        """Memory accesses of an uncompressed system: the baseline for percentages."""
        return self.writebacks + self.reads

    @property
    def extra_accesses(self) -> int:
        """Data movement: split lines, line moves, page moves."""
        return self.split_accesses + self.line_move_accesses + self.page_move_accesses

    @property
    def total_extra(self) -> int:
        """Data movement plus metadata-cache misses (what Fig. 6 plots)."""
        return self.extra_accesses + self.md_accesses

    @property
    def extra_pct(self) -> float:
        return 100 * self.extra_accesses / self.accesses if self.accesses else 0.0

    @property
    def total_extra_pct(self) -> float:
        return 100 * self.total_extra / self.accesses if self.accesses else 0.0

    @property
    def ratio_loss_pct(self) -> float:
        """Compression given up against an ideal repack of the final data (Fig. 7)."""
        return 100 * (1 - self.ratio_end / self.ratio_ideal) if self.ratio_ideal else 0.0

    def as_row(self) -> dict:
        row = {k: v for k, v in asdict(self).items() if k != "ratio_series"}
        row["accesses"] = self.accesses
        row["extra_accesses"] = self.extra_accesses
        row["total_extra"] = self.total_extra
        row["extra_pct"] = round(self.extra_pct, 3)
        row["total_extra_pct"] = round(self.total_extra_pct, 3)
        row["ratio_start"] = round(self.ratio_start, 4)
        row["ratio_end"] = round(self.ratio_end, 4)
        row["ratio_ideal"] = round(self.ratio_ideal, 4)
        row["ratio_loss_pct"] = round(self.ratio_loss_pct, 3)
        return row


class DynamicModel:
    """Page states plus counters; feed it writes with write() or writeback()."""

    def __init__(
        self,
        cfg: DynamicConfig = COMPRESSO_DYNAMIC,
        page_cfg: PageConfig = COMPRESSO_PAGE,
        bpc_cfg: bpc.BPCConfig = bpc.COMPRESSO,
        compress: Callable[[bytes], tuple[bytes, int]] | None = None,
        sample_every: int = 0,
        base: int = 0,
    ):
        if cfg.page_sizes is not None:
            page_cfg = replace(page_cfg, page_sizes=tuple(cfg.page_sizes))
        if cfg.bins is not None:
            bpc_cfg = replace(bpc_cfg, bins=tuple(cfg.bins))
        if page_cfg.packing != "linepack":
            raise ValueError("the dynamic model needs LinePack packing")
        if bpc_cfg.line_bytes != ACCESS:
            raise ValueError("writebacks are 64 B lines: bpc_cfg.line_bytes must be 64")
        self.cfg, self.page_cfg, self.bpc_cfg = cfg, page_cfg, bpc_cfg
        self.compress = compress or (lambda line: bpc.compress_line(line, bpc_cfg))
        self.sample_every, self.base = sample_every, base
        self.lines_per_page = page_cfg.page_bytes // ACCESS
        self.pages: dict[int, PageState] = {}
        self.cache = MetadataCache(cfg.md_cache_entries, cfg.md_cache_ways)
        self.global_counter = 0  # 3-bit global predictor counter
        self.stats = DynamicStats()
        self._static_pages = 0  # pages never written: only their size is kept
        self._static_bytes = 0
        self._bytes = 0  # allocated bytes over all pages

    # ---- set-up ----------------------------------------------------------

    def add_page(
        self, page_no: int, sizes: Sequence[int], zero: bool = False, size: int | None = None
    ) -> PageState:
        """Load a page from its lines' binned sizes (static LinePack, #2).

        `size` overrides the allocated bytes (tests: a page with spare room).
        """
        packed = page.pack_page(sizes, self.page_cfg, ACCESS, zero=zero)
        p = PageState(
            bytearray(packed.line_sizes), bytearray(sizes), packed.size, packed.compressed
        )
        if size is not None:
            if size < p.used:
                raise ValueError(f"size {size} < packed bytes {p.used}")
            p.size = size
        if page_no in self.pages:
            self._bytes -= self.pages[page_no].size
        self.pages[page_no] = p
        self._bytes += p.size
        return p

    def add_static(self, pages: int, page_bytes: int) -> None:
        """Account for pages that are never written (their allocated bytes only)."""
        self._static_pages += pages
        self._static_bytes += page_bytes
        self._bytes += page_bytes

    def page(self, page_no: int) -> PageState:
        return self.pages[page_no]

    def ratio(self) -> float:
        n = len(self.pages) + self._static_pages
        return n * self.page_cfg.page_bytes / self._bytes if self._bytes else float("inf")

    def ideal_ratio(self) -> float:
        """Ratio if every page were freshly repacked from its current data."""
        n = len(self.pages) + self._static_pages
        ideal = self._static_bytes + sum(
            page.round_page(sum(p.cur), self.page_cfg) for p in self.pages.values()
        )
        return n * self.page_cfg.page_bytes / ideal if ideal else float("inf")

    # ---- writes ----------------------------------------------------------

    def locate(self, addr: int) -> tuple[int, int]:
        """(page number, line in page) of a physical address."""
        if addr < self.base:
            raise ValueError(f"writeback {addr:#x} below the snapshot base {self.base:#x}")
        return divmod((addr - self.base) // ACCESS, self.lines_per_page)

    def binned(self, data: bytes, bits: int | None = None) -> int:
        """Binned size of a 64 B line under this model's compressor and bins.

        `bits` (the compressed size) can be passed in to compress once for many models.
        """
        if bits is None:
            _, bits = self.compress(data)
        return bpc.binned_bytes(data, bits, self.bpc_cfg)

    def read(self, page_no: int, line: int, cycle: int = 0) -> None:
        """One LLC read miss: a metadata lookup, plus a second access for a split line."""
        self.stats.reads += 1
        self._touch(page_no)
        p = self.pages.get(page_no)
        if p is not None and p.compressed and line not in p.inflated and self._is_split(p, line):
            self.stats.split_accesses += 1

    def writeback(self, wb: trace.Writeback) -> None:
        """Compress and bin the new data, then write() it."""
        page_no, line = self.locate(wb.addr)
        self.write(page_no, line, self.binned(wb.data), wb.cycle)

    def write(self, page_no: int, line: int, new: int, cycle: int = 0) -> None:
        """One writeback of `new` binned bytes to `line` of page `page_no`."""
        s = self.stats
        if s.writebacks == 0:
            s.ratio_start = self.ratio()
            if self.sample_every:
                s.ratio_series.append((0, cycle, s.ratio_start))
        s.writebacks += 1
        self._touch(page_no)
        p = self.pages.get(page_no)
        if p is None:  # outside the snapshot: starts as a zero page
            p = self.add_page(page_no, [0] * self.lines_per_page)

        old, p.cur[line] = p.cur[line], new
        if p.predicted and new > p.shadow[line]:
            p.pred_hit = True

        if not p.compressed or new <= p.room(line):
            if new < old:
                s.line_underflows += 1
                p.local = max(0, p.local - 1)
            if p.compressed and line not in p.inflated and self._is_split(p, line):
                s.split_accesses += 1
        else:
            self._overflow(p, line)

        if self.sample_every and s.writebacks % self.sample_every == 0:
            s.ratio_series.append((s.writebacks, cycle, self.ratio()))

    def finish(self) -> DynamicStats:
        """Settle open predictions and record the final ratio."""
        for p in self.pages.values():
            self._resolve_prediction(p)
        s = self.stats
        s.ratio_end = self.ratio()
        s.ratio_ideal = self.ideal_ratio()
        s.md_hits, s.md_misses = self.cache.hits, self.cache.misses
        if self.sample_every and (not s.ratio_series or s.ratio_series[-1][0] != s.writebacks):
            cycle = s.ratio_series[-1][1] if s.ratio_series else 0
            s.ratio_series.append((s.writebacks, cycle, s.ratio_end))
        return s

    # ---- mechanisms ------------------------------------------------------

    def _overflow(self, p: PageState, line: int) -> None:
        cfg, s = self.cfg, self.stats
        s.line_overflows += 1
        p.local = min(3, p.local + 1)
        has_pointer = len(p.inflated) < cfg.max_inflated

        if cfg.predictor and p.local >= 2 and self.global_counter >= 4:
            self._make_raw(p)
        elif not cfg.inflation_room:  # naive: grow in place, shift everything after it
            before = p.used
            p.slots[line] = p.cur[line]
            if p.packed <= p.size:
                s.line_move_accesses += 2 * _blocks(sum(p.slots[line + 1 :]))
            else:
                self._recompress(p, before)
        elif has_pointer and p.free >= ACCESS:
            self._inflate(p, line)
        elif cfg.expansion and has_pointer and p.size < self.page_cfg.page_bytes:
            s.expansions += 1
            self._set_size(p, next(x for x in self.page_cfg.page_sizes if x > p.size))
            self._bump_global(+1)  # the page still grew a size, only cheaply
            self._inflate(p, line)
        else:
            self._recompress(p)

    def _inflate(self, p: PageState, line: int) -> None:
        p.inflated.append(line)  # its old slot is left as is
        self.stats.inflated_lines += 1

    def _relayout(self, p: PageState, old_used: int | None = None) -> int:
        """Repack the page from its lines' current sizes; return the page-move accesses.

        `old_used` is the bytes to read (default: what the page holds now).
        """
        old_used = p.used if old_used is None else old_used
        packed = sum(p.cur)
        size = page.round_page(packed, self.page_cfg)
        p.inflated = []
        if size >= self.page_cfg.page_bytes:
            p.compressed, p.slots = False, bytearray([ACCESS] * self.lines_per_page)
            new_bytes = size = self.page_cfg.page_bytes
        else:
            p.compressed, p.slots, new_bytes = True, bytearray(p.cur), packed
        self._set_size(p, size)
        return _blocks(old_used) + _blocks(new_bytes)

    def _recompress(self, p: PageState, old_used: int | None = None) -> None:
        s = self.stats
        old = p.size
        s.recompressions += 1
        s.page_move_accesses += self._relayout(p, old_used)
        if p.size > old:
            s.page_overflows += 1
            self._bump_global(+1)
            if self.cfg.predictor:
                s.predictor_fn += 1  # a page overflow the predictor didn't prevent
        elif p.size < old:
            s.page_underflows += 1
            self._bump_global(-1)

    def _make_raw(self, p: PageState) -> None:
        s = self.stats
        s.raw_conversions += 1
        s.page_move_accesses += _blocks(p.used) + self.lines_per_page
        p.shadow = bytes(p.room(i) for i in range(self.lines_per_page))
        p.predicted, p.pred_hit = True, False
        p.compressed, p.inflated = False, []
        p.slots = bytearray([ACCESS] * self.lines_per_page)
        self._set_size(p, self.page_cfg.page_bytes)

    def _resolve_prediction(self, p: PageState) -> None:
        if p.predicted:
            if p.pred_hit:
                self.stats.predictor_tp += 1
            else:
                self.stats.predictor_fp += 1
            p.predicted = False

    def _touch(self, page_no: int) -> None:
        p = self.pages.get(page_no)
        half = self.cfg.md_half_entries and p is not None and not p.compressed
        misses = self.cache.misses
        evicted = self.cache.access(page_no, ACCESS // 2 if half else ACCESS)
        self.stats.md_accesses += self.cache.misses - misses
        for e in evicted:
            self.stats.md_evictions += 1
            q = self.pages.get(e)
            if q is None:
                continue
            q.local = 0  # the local counter lives in the evicted cache entry
            self._resolve_prediction(q)
            if self.cfg.repacking:
                self._repack(q)

    def _repack(self, p: PageState) -> None:
        """Recompress if that frees at least one chunk (known from metadata, no reads)."""
        if page.round_page(sum(p.cur), self.page_cfg) >= p.size:
            return
        s = self.stats
        s.repacks += 1
        s.page_underflows += 1
        s.page_move_accesses += self._relayout(p)
        self._bump_global(-1)

    def _bump_global(self, d: int) -> None:
        self.global_counter = min(7, max(0, self.global_counter + d))

    def _set_size(self, p: PageState, size: int) -> None:
        self._bytes += size - p.size
        p.size = size

    def _is_split(self, p: PageState, line: int) -> bool:
        n = p.slots[line]
        off = sum(p.slots[:line])
        return n > 0 and off // ACCESS != (off + n - 1) // ACCESS


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


def load_many(
    t: trace.Trace,
    configs: Sequence[DynamicConfig],
    page_cfg: PageConfig = COMPRESSO_PAGE,
    bpc_cfg: bpc.BPCConfig = bpc.COMPRESSO,
    compress: Callable[[bytes], tuple[bytes, int]] | None = None,
    sample_every: int = 0,
) -> list[DynamicModel]:
    """One model per config, all loaded from the snapshot in one streaming pass.

    Each line is compressed once; every model bins it with its own bins and
    packs pages with its own page sizes. Only pages that get a writeback (or
    a read) keep full state; the others add their static page size to the totals.
    """
    compress = compress or (lambda line: bpc.compress_line(line, bpc_cfg))
    models = [
        DynamicModel(c, page_cfg, bpc_cfg, compress, sample_every, t.base) for c in configs
    ]
    n = page_cfg.page_bytes
    touched = {(wb.addr - t.base) // n for wb in trace.iter_writebacks(t.writebacks)}
    if t.reads is not None:
        touched |= {(r.addr - t.base) // n for r in trace.iter_reads(t.reads)}
    snapshot = page.iter_pages(t.snapshot, ACCESS, n) if t.snapshot is not None else ()
    for offset, lines, _ in snapshot:
        zero = not any(map(any, lines))
        bits = [0 if zero else compress(line)[1] for line in lines]
        for m in models:
            sizes = [m.binned(line, b) for line, b in zip(lines, bits)]
            if offset // n in touched:
                m.add_page(offset // n, sizes, zero)
            else:
                m.add_static(1, page.pack_page(sizes, m.page_cfg, ACCESS, zero).size)
    return models


def load(t: trace.Trace, cfg: DynamicConfig = COMPRESSO_DYNAMIC, **kw) -> DynamicModel:
    return load_many(t, [cfg], **kw)[0]


def _events(t: trace.Trace) -> Iterator[trace.Writeback | trace.Read]:
    """Writebacks and reads in cycle order (reads first on a tie)."""
    wbs = trace.iter_writebacks(t.writebacks)
    if t.reads is None:
        return wbs
    return heapq.merge(trace.iter_reads(t.reads), wbs, key=lambda e: e.cycle)


def replay_many(
    directory: str | Path, configs: Sequence[DynamicConfig], **kw
) -> list[DynamicStats]:
    """Replay a trace directory once, feeding every access to one model per config."""
    t = trace.load_trace(directory)
    models = load_many(t, configs, **kw)
    m0 = models[0]
    for ev in _events(t):
        page_no, line = m0.locate(ev.addr)
        if isinstance(ev, trace.Read):
            for m in models:
                m.read(page_no, line, ev.cycle)
            continue
        _, bits = m0.compress(ev.data)  # compress once, bin per model
        for m in models:
            m.write(page_no, line, m.binned(ev.data, bits), ev.cycle)
    return [m.finish() for m in models]


def replay(directory: str | Path, cfg: DynamicConfig = COMPRESSO_DYNAMIC, **kw) -> DynamicStats:
    return replay_many(directory, [cfg], **kw)[0]


def fig6(directory: str | Path, base: DynamicConfig = COMPRESSO_DYNAMIC, **kw) -> list[dict]:
    """Fig. 6 and Fig. 7 rows from one replay: one row per (bar, step), see fig6_steps."""
    steps = fig6_steps(base)
    stats = replay_many(directory, [c for _, _, c in steps], **kw)
    return [{"bar": bar, "step": step, **s.as_row()} for (bar, step, _), s in zip(steps, stats)]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    from compresso.cli import _parse_bins, _positive_int

    p = argparse.ArgumentParser(
        prog="compresso.dynamic", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    p.add_argument("trace", nargs="?", help="trace directory (snapshot.bin, writebacks.bin)")
    p.add_argument("--build-trace", nargs="+", metavar="DUMP",
                   help="diff successive dumps into a trace directory (--out)")  # fmt: skip
    p.add_argument("--out", default="results/", help="output directory (default: results/)")
    p.add_argument("--fig6", action="store_true",
                   help="Fig. 6 steps on both bars plus the Fig. 7 repacking pair")  # fmt: skip
    for name in ("inflation-room", "predictor", "expansion", "repacking", "md-cache-opt"):
        p.add_argument(f"--no-{name}", action="store_true", help=f"switch off {name}")
    p.add_argument("--md-cache-kb", type=_positive_int, default=96, help="metadata cache (96)")
    p.add_argument("--md-ways", type=_positive_int, default=8, help="metadata cache ways (8)")
    p.add_argument("--sample-every", type=_positive_int, default=None,
                   help="record the compression ratio every N writebacks")  # fmt: skip
    p.add_argument("--word-bits", type=int, choices=[8, 16, 32, 64], default=None)
    p.add_argument("--bins", type=_parse_bins, default=None, help="line bins, e.g. 0,8,32,64")
    p.add_argument("-q", "--quiet", action="store_true", help="don't print the table")
    return p


def _write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    def fail(msg: str) -> int:
        print(f"compresso.dynamic: error: {msg}", file=sys.stderr)
        return 2

    if args.build_trace:
        try:
            out = trace.build_trace_from_dumps(args.build_trace, args.out)
        except (ValueError, OSError) as e:
            return fail(str(e))
        if not args.quiet:
            print(f"wrote {out}")
        return 0
    if not args.trace:
        return fail("give a trace directory or --build-trace")

    bpc_cfg = bpc.COMPRESSO
    if args.word_bits is not None:
        bpc_cfg = replace(bpc_cfg, word_bits=args.word_bits)
    if args.bins is not None:
        bpc_cfg = replace(bpc_cfg, bins=args.bins)
    cfg = DynamicConfig(
        inflation_room=not args.no_inflation_room,
        predictor=not args.no_predictor,
        expansion=not args.no_expansion,
        repacking=not args.no_repacking,
        md_half_entries=not args.no_md_cache_opt,
        md_cache_entries=args.md_cache_kb * 1024 // 64,
        md_cache_ways=args.md_ways,
    )
    kw = {"bpc_cfg": bpc_cfg}
    name = Path(args.trace).resolve().name
    out = Path(args.out)
    try:
        if args.fig6:
            rows = fig6(args.trace, cfg, **kw)
            path = out / f"{name}.fig6.csv"
        else:
            sample = args.sample_every or 0
            stats = replay(args.trace, cfg, sample_every=sample, **kw)
            rows = [{"config": "custom", **stats.as_row()}]
            path = out / f"{name}.dynamic.csv"
    except (ValueError, OSError) as e:
        return fail(str(e))

    out.mkdir(parents=True, exist_ok=True)
    _write_csv(path, rows)
    if not args.fig6 and stats.ratio_series:
        series = [
            {"writeback": w, "cycle": c, "ratio": round(r, 4)} for w, c, r in stats.ratio_series
        ]
        _write_csv(out / f"{name}.ratio.csv", series)
    if not args.quiet:
        cols = ["bar", "step"] if args.fig6 else ["config"]
        cols += ["accesses", "total_extra_pct", "split_accesses", "line_move_accesses",
                 "page_move_accesses", "md_accesses", "line_overflows", "page_overflows",
                 "inflated_lines", "expansions", "raw_conversions", "repacks", "ratio_end",
                 "ratio_loss_pct"]  # fmt: skip
        widths = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
        print("  ".join(c.ljust(widths[c]) for c in cols))
        for r in rows:
            print("  ".join(str(r[c]).ljust(widths[c]) for c in cols))
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
