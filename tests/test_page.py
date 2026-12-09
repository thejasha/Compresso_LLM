"""Static page model tests (issue #2): LinePack, 512 B page packing, metadata, LCP."""

import os
import random
import struct

import pytest

from compresso import bpc, page
from compresso.page import PageConfig, PageStats, pack_page

LINES = 64  # lines in a 4 KB page


def _sizes(*head: int) -> list[int]:
    """A page's binned line sizes: `head`, then zero lines."""
    return [*head] + [0] * (LINES - len(head))


# ---------------------------------------------------------------------------
# LinePack
# ---------------------------------------------------------------------------


def test_zero_page_is_0_bytes_with_zero_flag():
    p = pack_page(_sizes(), zero=True)
    assert (p.size, p.zero, p.compressed, p.split_lines) == (0, True, True, 0)
    assert p.packed_bytes == 0


def test_all_zero_sizes_imply_zero_page():
    assert pack_page(_sizes()).zero


def test_incompressible_page_is_4096_uncompressed():
    p = pack_page([64] * LINES)
    assert (p.size, p.zero, p.compressed) == (4096, False, False)
    assert p.offsets == tuple(64 * i for i in range(LINES))
    assert p.split_lines == 0


def test_page_that_rounds_to_4k_is_stored_uncompressed():
    # 56 raw lines + 8 x 32 B = 3840 B: still needs all 8 chunks, so it is not worth compressing.
    p = pack_page([64] * 56 + [32] * 8)
    assert p.packed_bytes == 3840
    assert (p.size, p.compressed) == (4096, False)
    assert p.line_sizes == (64,) * LINES  # every line stored raw


def test_hand_checked_mixed_page():
    # line:    0   1   2   3  4   5  6   rest
    # size:    8  32  64   8  0  32  8   0
    # offset:  0   8  40 104 112 112 144 152
    # line 2 spans [40, 104) -> crosses 64; line 5 spans [112, 144) -> crosses 128.
    p = pack_page(_sizes(8, 32, 64, 8, 0, 32, 8))
    assert p.offsets[:8] == (0, 8, 40, 104, 112, 112, 144, 152)
    assert p.offsets[-1] == 152
    assert p.packed_bytes == 152
    assert p.split_lines == 2
    assert (p.size, p.zero, p.compressed) == (512, False, True)


def test_line_ending_exactly_on_a_boundary_is_not_split():
    p = pack_page(_sizes(32, 32, 8, 8, 8, 8, 64))  # 32+32 = 64, then 4x8 = 96, then [96, 160)
    assert p.split_lines == 1


@pytest.mark.parametrize(
    "packed, size8, size4",
    [(1, 512, 512), (512, 512, 512), (513, 1024, 1024), (1025, 1536, 2048), (2049, 2560, 4096),
     (3584, 3584, 4096), (3585, 4096, 4096)],
)  # fmt: skip
def test_page_size_rounding_8_vs_4_sizes(packed, size8, size4):
    assert page.round_page(packed, PageConfig()) == size8
    assert page.round_page(packed, PageConfig(page_sizes=page.PAGE_SIZES_4)) == size4


def test_page_size_sets():
    assert page.PAGE_SIZES_8 == (512, 1024, 1536, 2048, 2560, 3072, 3584, 4096)
    assert page.PAGE_SIZES_4 == (512, 1024, 2048, 4096)


def test_4_page_sizes_round_a_mixed_page_up():
    sizes = [64] * 20 + [8] * 44  # 1280 + 352 = 1632 B
    assert pack_page(sizes).size == 2048
    assert pack_page(sizes, PageConfig(page_sizes=page.PAGE_SIZES_4)).size == 2048
    sizes = [64] * 18 + [8] * 46  # 1152 + 368 = 1520 B
    assert pack_page(sizes).size == 1536
    assert pack_page(sizes, PageConfig(page_sizes=page.PAGE_SIZES_4)).size == 2048


@pytest.mark.parametrize(
    "kwargs",
    [{"page_sizes": (512, 1024)}, {"page_sizes": (1024, 512, 4096)}, {"packing": "nope"},
     {"page_sizes": ()}],
)  # fmt: skip
def test_bad_page_config(kwargs):
    with pytest.raises(ValueError):
        PageConfig(**kwargs)


def test_wrong_number_of_lines_rejected():
    with pytest.raises(ValueError, match="64 lines"):
        pack_page([8] * 63)


# ---------------------------------------------------------------------------
# LCP packing (Fig. 2 comparison): one target size per page, exceptions raw
# ---------------------------------------------------------------------------

LCP = PageConfig(packing="lcp")


def test_lcp_picks_the_target_that_minimises_the_page():
    # 60 lines of 8 B + 4 raw: target 8 -> 64*8 + 4*64 = 768 B; target 64 -> 4096 B.
    p = pack_page([8] * 60 + [64] * 4, LCP)
    assert (p.lcp_target, p.exceptions, p.packed_bytes, p.size) == (8, 4, 768, 1024)
    assert p.offsets[:2] == (0, 8)
    assert p.offsets[60:] == (512, 576, 640, 704)  # exception region after the 64 slots
    assert p.line_sizes[0] == 8 and p.line_sizes[63] == 64


def test_lcp_zero_lines_still_take_a_slot():
    # LinePack: 32 x 32 B = 1024 B. LCP must give every line (zeros too) a 32 B slot:
    # target 32 -> 64*32 = 2048 B; target 8 -> 512 + 32 exceptions*64 = 2560 B.
    sizes = [32, 0] * 32
    assert pack_page(sizes).packed_bytes == 1024
    p = pack_page(sizes, LCP)
    assert p.packed_bytes == 2048
    assert p.size == 2048


def test_lcp_target_is_never_zero():
    # Line i lives at i * target, so a 0 B target can't address anything. A mostly-zero
    # page needs the smallest non-zero slot: target 8 -> 64*8 + 4*64 = 768 B -> 1 KB
    # (a 0 B target would give 4*64 = 256 B -> 512 B, i.e. LinePack in disguise).
    p = pack_page([0] * 60 + [64] * 4, LCP)
    assert (p.lcp_target, p.exceptions, p.packed_bytes, p.size) == (8, 4, 768, 1024)
    assert pack_page([0] * 60 + [64] * 4).size == 512  # LinePack


def test_lcp_never_beats_linepack():
    rng = random.Random(1)
    for _ in range(200):
        sizes = [rng.choice((0, 8, 32, 64)) for _ in range(LINES)]
        assert pack_page(sizes, LCP).size >= pack_page(sizes).size


def test_lcp_zero_page_and_incompressible_page():
    assert pack_page(_sizes(), LCP).size == 0
    p = pack_page([64] * LINES, LCP)
    assert (p.size, p.compressed, p.exceptions) == (4096, False, 0)


def test_lcp_split_lines_use_the_slot_size():
    # target 32: slots never cross a 64 B boundary; exceptions start at 64*32 = 2048 (aligned).
    p = pack_page([32] * 60 + [64] * 4, LCP)
    assert p.lcp_target == 32 and p.split_lines == 0


# ---------------------------------------------------------------------------
# PageStats: ratios with and without metadata
# ---------------------------------------------------------------------------


def test_page_stats_ratios_and_histogram():
    s = PageStats()
    s.add(pack_page(_sizes()))  # zero page: 0 B
    s.add(pack_page(_sizes(8, 32, 64, 8, 0, 32, 8)))  # 512 B, 2 splits
    s.add(pack_page([64] * LINES))  # 4096 B uncompressed
    assert (s.pages, s.zero_pages, s.uncompressed_pages) == (3, 1, 1)
    assert s.page_bytes == 512 + 4096
    assert s.metadata_bytes == 3 * 64
    assert s.split_lines == 2
    assert s.ratio() == pytest.approx(3 * 4096 / 4608)
    assert s.ratio(metadata=True) == pytest.approx(3 * 4096 / (4608 + 192))
    assert s.split_pct() == pytest.approx(100 * 2 / (3 * 64))
    assert s.hist_str() == "0:1;512:1;4096:1"


def test_page_stats_empty():
    s = PageStats()
    assert s.ratio() == float("inf") and s.split_pct() == 0.0 and s.hist_str() == ""


# ---------------------------------------------------------------------------
# Streaming over a dump
# ---------------------------------------------------------------------------


def _ramp_line(start: int) -> bytes:
    return b"".join(struct.pack("<H", (start + i) & 0xFFFF) for i in range(32))


def test_iter_pages_groups_64_lines_and_pads_the_tail(tmp_path):
    data = os.urandom(64 * (2 * LINES + 5))
    p = tmp_path / "d.bin"
    p.write_bytes(data)
    for chunk in (1, 7, 1000):
        got = list(page.iter_pages(p, chunk_lines=chunk))
        assert [off for off, _, _ in got] == [0, 4096, 8192]
        assert [n for _, _, n in got] == [LINES, LINES, 5]
        assert all(len(lines) == LINES for _, lines, _ in got)
        assert b"".join(got[0][1]) == data[:4096]
        assert got[2][1][5:] == [bytes(64)] * (LINES - 5)  # padded with zero lines


def test_iter_pages_limit_lines(tmp_path):
    p = tmp_path / "d.bin"
    p.write_bytes(os.urandom(64 * 200))
    got = list(page.iter_pages(p, limit_lines=70))
    assert [n for _, _, n in got] == [64, 6]


def test_pack_dump_uses_bpc_bins(tmp_path):
    # page 0: all zero -> 0 B. page 1: 64 ramp lines (8 B bin each) = 512 B.
    # page 2: random -> 4096 B uncompressed.
    data = bytes(4096) + b"".join(_ramp_line(i) for i in range(LINES)) + os.urandom(4096)
    p = tmp_path / "d.bin"
    p.write_bytes(data)
    packs = [pk for _, pk in page.pack_dump(p, bpc.compress_line, bpc.COMPRESSO)]
    assert [pk.size for pk in packs] == [0, 512, 4096]
    assert packs[0].zero and not packs[2].compressed
    assert set(packs[1].line_sizes) == {8}


def test_count_splits_lines_wider_than_an_access():
    # A 128 B line needs 2 accesses anyway; it is split only if it touches 3.
    assert page.count_splits([0, 128], [128, 128]) == 0
    assert page.count_splits([8], [128]) == 1
    assert page.count_splits([0, 8, 40], [8, 32, 0]) == 0  # 0 B lines never split
