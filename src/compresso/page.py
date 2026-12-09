"""Static page model: LinePack, 512 B page packing, metadata (issue #2).

Compresso (MICRO'18) stores each 4 KB OS page as a variable number of 512 B
chunks plus a 64 B metadata entry. This module turns the binned sizes of a
page's 64 lines into what the memory controller would allocate:

- LinePack (§II-C): a line's offset is the sum of the binned sizes before it.
- Page packing (§II-D): the packed bytes are rounded up to one of 8 page sizes
  (512 B .. 4 KB in 512 B steps), or 4 sizes (512 B / 1 KB / 2 KB / 4 KB) for
  the variable-sized-chunk comparison (§IV-A1).
- Zero page (§III): all lines zero -> 0 B, zero flag set.
- Uncompressed page (§III): a page that rounds up to 4 KB anyway is stored raw
  (compressed flag cleared, every line 64 B and aligned).
- Split accesses (§IV-A2): lines whose bytes cross a 64 B boundary.
- Metadata (§III): 64 B per page, reported in a second ratio.

LCP-packing (§II-C, Fig. 2) is a flag (`PageConfig(packing="lcp")`): one
target size per page, lines that don't fit stored raw in an exception region.

The model only sees binned line sizes, so it works with any line compressor
(BPC, BDI, ...) that returns `(payload, size_bits)`; `pack_dump` bins the
sizes with `bpc.binned_bytes`, which uses only `cfg.bins` and `cfg.line_bytes`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from compresso import PAGE_BYTES, bpc
from compresso.dump import iter_lines

PAGE_SIZES_8 = tuple(range(512, PAGE_BYTES + 1, 512))  # Compresso: incremental 512 B chunks
PAGE_SIZES_4 = (512, 1024, 2048, 4096)  # variable-sized chunks (§II-D, §IV-A1)
PACKINGS = ("linepack", "lcp")


@dataclass(frozen=True)
class PageConfig:
    # OS page size. Compresso: 4 KB (bigger pages are split into 4 KB pieces).
    page_bytes: int = PAGE_BYTES

    # Allowed MPA page sizes, ascending; the largest must be page_bytes.
    #   Compresso: 8 sizes (1.85x). 4 sizes reach only 1.59x but resize less (§IV-A1).
    page_sizes: tuple[int, ...] = PAGE_SIZES_8

    # Metadata entry per OS page (§III): 64 B = 1.6% of memory.
    metadata_bytes: int = 64

    # DRAM access granularity: a line whose bytes cross a multiple of this is a
    # split access and costs a second memory access (§IV-A2).
    access_bytes: int = 64

    # "linepack" (Compresso) or "lcp" (one target line size per page, Fig. 2).
    packing: str = "linepack"

    # LCP only: the slot sizes a page may pick as its target. Line i sits at
    # i * target, so 0 is not allowed. Default: Compresso's non-zero bins.
    lcp_targets: tuple[int, ...] = (8, 32, 64)

    def __post_init__(self):
        if not self.page_sizes or list(self.page_sizes) != sorted(set(self.page_sizes)):
            raise ValueError(f"page_sizes must be ascending and unique: {self.page_sizes}")
        if self.page_sizes[-1] != self.page_bytes or self.page_sizes[0] <= 0:
            raise ValueError(f"page_sizes must be positive and end at {self.page_bytes}")
        if self.packing not in PACKINGS:
            raise ValueError(f"packing must be one of {PACKINGS}, got {self.packing!r}")
        if not self.lcp_targets or min(self.lcp_targets) <= 0:
            raise ValueError(f"lcp_targets must be positive sizes: {self.lcp_targets}")

    @property
    def chunk_bytes(self) -> int:  # smallest allocation, 512 B
        return self.page_sizes[0]


COMPRESSO_PAGE = PageConfig()


@dataclass(frozen=True)
class PackedPage:
    """One OS page as stored in machine memory."""

    size: int  # bytes allocated (one of page_sizes), 0 for a zero page
    packed_bytes: int  # bytes the packing needs before rounding up to a page size
    zero: bool  # zero flag: every line is zero, nothing allocated
    compressed: bool  # cleared when the page is stored raw at page_bytes
    offsets: tuple[int, ...]  # byte offset of each line inside the page
    line_sizes: tuple[int, ...]  # bytes each line occupies as stored
    split_lines: int  # lines crossing an access_bytes boundary
    lcp_target: int | None = None  # LCP only: the page's target line size
    exceptions: int = 0  # LCP only: lines stored raw in the exception region


def linepack_offsets(sizes: Sequence[int]) -> list[int]:
    """LinePack: each line starts where the previous one ends."""
    offsets, at = [], 0
    for s in sizes:
        offsets.append(at)
        at += s
    return offsets


def count_splits(offsets: Sequence[int], sizes: Sequence[int], access_bytes: int = 64) -> int:
    """Lines whose bytes [offset, offset + size) touch more access_bytes blocks than needed.

    For lines up to 64 B this is "crosses a 64 B boundary" (§IV-A2).
    """
    a = access_bytes
    return sum(
        1 for o, s in zip(offsets, sizes) if s and (o + s - 1) // a - o // a + 1 > -(-s // a)
    )


def round_page(packed: int, cfg: PageConfig = COMPRESSO_PAGE) -> int:
    """Smallest allowed page size holding `packed` bytes (0 stays 0)."""
    if packed <= 0:
        return 0
    return next((p for p in cfg.page_sizes if p >= packed), cfg.page_bytes)


def _lcp_layout(
    sizes: Sequence[int], line_bytes: int, targets: Sequence[int] = (8, 32, 64)
) -> tuple[int, list[int], list[int], int]:
    """LCP: pick the target size that minimises the page; return (target, offsets, stored, exc).

    The target is one of `targets` (never 0). Every line has a fixed slot of
    the target size (zero lines too: LCP has no per-line zero size). Bigger lines are exceptions, stored raw after the
    slots; their slot stays reserved, so the page needs n*target + exc*64 B.
    Ties go to the larger target (fewer exceptions). LCP's own limit on
    exceptions per page isn't modelled: too many simply makes the page raw.
    """
    n = len(sizes)
    best = None
    # Line i sits at i * target, so the target must be non-zero: zero lines get a
    # slot like any other line. Candidates are the configured targets (+ raw).
    for t in sorted({t for t in targets if t <= line_bytes} | {line_bytes}, reverse=True):
        exc = sum(1 for s in sizes if s > t)
        packed = n * t + exc * line_bytes
        if best is None or packed < best[1]:
            best = (t, packed)
    target = best[0]
    offsets, stored, k = [], [], 0
    for i, s in enumerate(sizes):
        if s <= target:
            offsets.append(i * target)
            stored.append(target)
        else:
            offsets.append(n * target + k * line_bytes)
            stored.append(line_bytes)
            k += 1
    return target, offsets, stored, k


def pack_page(
    sizes: Sequence[int],
    cfg: PageConfig = COMPRESSO_PAGE,
    line_bytes: int = 64,
    zero: bool = False,
) -> PackedPage:
    """Pack one page from its lines' binned sizes (bytes, e.g. from bpc.binned_bytes).

    `zero` marks an all-zero page; a page whose lines all bin to 0 B is one too.
    """
    n = cfg.page_bytes // line_bytes
    if len(sizes) != n:
        raise ValueError(f"a {cfg.page_bytes} B page has {n} lines, got {len(sizes)}")
    if zero or not any(sizes):
        return PackedPage(0, 0, True, True, (0,) * n, (0,) * n, 0)

    target, exc = None, 0
    if cfg.packing == "lcp":
        target, offsets, stored, exc = _lcp_layout(sizes, line_bytes, cfg.lcp_targets)
        packed = n * target + exc * line_bytes
    else:
        offsets, stored = linepack_offsets(sizes), list(sizes)
        packed = sum(stored)
    size = round_page(packed, cfg)

    if size >= cfg.page_bytes:  # doesn't fit below 4 KB: store it raw, lines aligned
        offsets = [i * line_bytes for i in range(n)]
        stored = [line_bytes] * n
        return PackedPage(
            cfg.page_bytes, packed, False, False, tuple(offsets), tuple(stored),
            count_splits(offsets, stored, cfg.access_bytes),
        )  # fmt: skip
    return PackedPage(
        size, packed, False, True, tuple(offsets), tuple(stored),
        count_splits(offsets, stored, cfg.access_bytes), target, exc,
    )  # fmt: skip


@dataclass
class PageStats:
    """Running page totals for one group. Constant size, whatever the dump size."""

    page_bytes_orig: int = PAGE_BYTES
    metadata_per_page: int = 64
    pages: int = 0
    zero_pages: int = 0
    uncompressed_pages: int = 0
    page_bytes: int = 0  # sum of allocated page sizes
    split_lines: int = 0
    lines: int = 0  # lines in the counted pages (pages x lines per page)
    hist: Counter = field(default_factory=Counter)  # page size -> pages

    @classmethod
    def for_config(cls, cfg: PageConfig) -> PageStats:
        return cls(page_bytes_orig=cfg.page_bytes, metadata_per_page=cfg.metadata_bytes)

    def add(self, p: PackedPage) -> None:
        self.pages += 1
        self.zero_pages += p.zero
        self.uncompressed_pages += not p.compressed
        self.page_bytes += p.size
        self.split_lines += p.split_lines
        self.lines += len(p.offsets)
        self.hist[p.size] += 1

    @property
    def orig_bytes(self) -> int:
        return self.pages * self.page_bytes_orig

    @property
    def metadata_bytes(self) -> int:
        return self.pages * self.metadata_per_page

    def ratio(self, metadata: bool = False) -> float:
        """Original bytes / (sum of page sizes [+ 64 B metadata per page])."""
        comp = self.page_bytes + (self.metadata_bytes if metadata else 0)
        return self.orig_bytes / comp if comp else float("inf")

    def split_pct(self) -> float:
        return 100 * self.split_lines / self.lines if self.lines else 0.0

    def hist_str(self) -> str:
        return ";".join(f"{s}:{n}" for s, n in sorted(self.hist.items()))


def iter_pages(
    path: str | Path,
    line_bytes: int = 64,
    page_bytes: int = PAGE_BYTES,
    chunk_lines: int = 1 << 16,
    limit_lines: int | None = None,
) -> Iterator[tuple[int, list[bytes], int]]:
    """Yield (byte_offset, lines, n_real) for each page of a dump, streaming.

    Built on dump.iter_lines, so memory use is one page whatever the dump
    size. A trailing partial page is padded with zero lines up to a full page
    (they cost 0 B under LinePack); `n_real` says how many lines are real.
    """
    n = page_bytes // line_bytes
    lines: list[bytes] = []
    start = 0
    for offset, line in iter_lines(path, line_bytes, chunk_lines, limit_lines):
        if not lines:
            start = offset
        lines.append(line)
        if len(lines) == n:
            yield start, lines, n
            lines = []
    if lines:
        real = len(lines)
        yield start, lines + [bytes(line_bytes)] * (n - real), real


def size_lines(
    lines: Sequence[bytes],
    compress: Callable[[bytes], tuple[bytes, int]],
    bpc_cfg: bpc.BPCConfig = bpc.COMPRESSO,
) -> list[tuple[int, int]]:
    """(size_bits, binned_bytes) for each line, with any line compressor."""
    out = []
    for line in lines:
        _, bits = compress(line)
        out.append((bits, bpc.binned_bytes(line, bits, bpc_cfg)))
    return out


def pack_dump(
    path: str | Path,
    compress: Callable[[bytes], tuple[bytes, int]],
    bpc_cfg: bpc.BPCConfig = bpc.COMPRESSO,
    cfg: PageConfig = COMPRESSO_PAGE,
    chunk_lines: int = 1 << 16,
    limit_lines: int | None = None,
) -> Iterator[tuple[int, PackedPage]]:
    """Yield (byte_offset, PackedPage) for every page of a dump, streaming."""
    for offset, lines, _ in iter_pages(
        path, bpc_cfg.line_bytes, cfg.page_bytes, chunk_lines, limit_lines
    ):
        sizes = [b for _, b in size_lines(lines, compress, bpc_cfg)]
        yield offset, pack_page(sizes, cfg, bpc_cfg.line_bytes, zero=not any(map(any, lines)))
