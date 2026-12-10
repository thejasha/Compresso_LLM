"""Dynamic model tests (issue #6): overflows, inflation room, predictor, repacking.

Most tests drive the model at the size level (`write(page, line, new_size)`)
so every count can be checked by hand. Costs are in 64 B memory accesses:
moving or recompressing data reads the old bytes and writes the new ones,
each rounded up to whole 64 B blocks.
"""

import os
import random
from dataclasses import replace

import pytest

from compresso import dynamic, trace
from compresso.dynamic import DynamicConfig, DynamicModel

NAIVE = DynamicConfig(inflation_room=False, predictor=False, expansion=False, repacking=False)
IR_ONLY = DynamicConfig(predictor=False, expansion=False, repacking=False)
IR_EXP = DynamicConfig(predictor=False, repacking=False)


def _model(cfg, *pages):
    m = DynamicModel(cfg)
    for i, sizes in enumerate(pages):
        m.add_page(i, sizes)
    return m


def _eights(n=32):
    """n lines of 8 B, the rest zero: 8n B packed, a 512 B page for n <= 64."""
    return [8] * n + [0] * (64 - n)


# ---------------------------------------------------------------------------
# Naive baseline: an overflow moves the rest of the page
# ---------------------------------------------------------------------------


def test_naive_line_overflow_moves_the_rest_of_the_page():
    m = _model(NAIVE, _eights())
    m.write(0, 0, 32)  # line 0 grows 8 -> 32: lines 1..31 (248 B = 4 blocks) read + written
    s = m.stats
    assert (s.line_overflows, s.line_move_accesses, s.page_move_accesses) == (1, 8, 0)
    assert m.page(0).size == 512
    m.write(0, 31, 64)  # last non-zero line grows: nothing after it moves
    assert (s.line_overflows, s.line_move_accesses) == (2, 8)
    assert m.page(0).packed == 280 - 8 + 64


def test_naive_page_overflow_recompresses_into_the_next_size():
    m = _model(NAIVE, _eights(64))  # 512 B packed, 512 B page
    m.write(0, 0, 32)  # 536 B no longer fits: read 8 blocks, write ceil(536/64) = 9
    s = m.stats
    assert (s.page_overflows, s.page_move_accesses, s.line_move_accesses) == (1, 17, 0)
    assert m.page(0).size == 1024
    assert m.global_counter == 1


def test_write_that_fits_is_in_place_and_underflow_is_tracked():
    m = _model(NAIVE, _eights())
    m.write(0, 0, 8)
    m.write(0, 1, 0)  # more compressible: underflow, stays in its 8 B slot
    s = m.stats
    assert (s.writebacks, s.line_overflows, s.line_underflows, s.extra_accesses) == (2, 0, 1, 0)
    assert m.page(0).packed == 256  # the slot is kept (hole), only repacking reclaims it


# ---------------------------------------------------------------------------
# Inflation room (Fig. 5a)
# ---------------------------------------------------------------------------


def test_inflation_room_takes_overflows_until_the_page_is_full():
    m = _model(IR_ONLY, _eights())  # 256 B packed in 512: room for 4 inflated lines
    for line in range(4):
        m.write(0, line, 64)
    s = m.stats
    assert (s.inflated_lines, s.extra_accesses) == (4, 0)
    assert m.page(0).inflated == [0, 1, 2, 3]
    assert m.page(0).free == 0

    # 5th overflow: no room, no expansion -> page overflow. Read 256 + 4x64 = 512 B
    # (8 blocks), recompress 5x64 + 27x8 = 536 B (9 blocks) into 1024 B.
    m.write(0, 4, 64)
    assert (s.page_overflows, s.page_move_accesses) == (1, 17)
    assert m.page(0).size == 1024 and m.page(0).inflated == []
    assert m.page(0).packed == 536


def test_inflated_line_is_rewritten_in_the_inflation_room():
    m = _model(IR_ONLY, _eights())
    m.write(0, 0, 64)
    m.write(0, 0, 32)  # fits its 64 B inflation slot: in place, an underflow
    assert (m.stats.inflated_lines, m.stats.line_overflows, m.stats.line_underflows) == (1, 1, 1)
    assert m.stats.extra_accesses == 0


def test_inflation_room_holds_at_most_17_lines():
    m = DynamicModel(IR_ONLY)
    m.add_page(0, [8] * 16 + [0] * 48, size=2048)  # 128 B packed, room for 30 inflated lines
    for line in range(17):
        m.write(0, line, 64)
    assert m.stats.inflated_lines == 17
    m.write(0, 17, 64)  # pointers full -> recompress even though there is space
    assert m.stats.recompressions == 1 and m.page(0).inflated == []


# ---------------------------------------------------------------------------
# Dynamic inflation-room expansion (Fig. 5c)
# ---------------------------------------------------------------------------


def test_expansion_adds_a_chunk_instead_of_recompressing():
    m = _model(IR_EXP, _eights())
    for line in range(5):
        m.write(0, line, 64)
    s = m.stats
    assert (s.expansions, s.inflated_lines, s.extra_accesses, s.page_overflows) == (1, 5, 0, 0)
    assert m.page(0).size == 1024
    assert m.global_counter == 1  # the page still grew a size, so the predictor sees it


def test_expansion_stops_at_17_inflated_lines():
    # 512 B holds 4 inflated lines, 1024 B 12, 1536 B 20 but only 17 pointers.
    m = _model(IR_EXP, _eights())
    for line in range(17):
        m.write(0, line, 64)
    s = m.stats
    assert (s.expansions, s.inflated_lines, s.extra_accesses) == (2, 17, 0)
    assert m.page(0).size == 1536
    # 18th: recompress. Read 256 + 17x64 = 1344 B (21 blocks); write 18x64 + 14x8 = 1264 B
    # (20 blocks) into the same 1536 B page: no page overflow.
    m.write(0, 17, 64)
    assert (s.recompressions, s.page_overflows, s.page_move_accesses) == (1, 0, 41)


def test_zero_page_streamed_line_by_line():
    """§IV-B2's example, first 18 writes: expansions, inflation room, one recompress."""
    m = _model(IR_EXP, [0] * 64)
    assert m.page(0).size == 0
    for line in range(17):  # 512 B: 8 lines, 1024 B: 16, 1536 B: 17 (pointer limit)
        m.write(0, line, 64)
    s = m.stats
    assert (s.expansions, s.inflated_lines, s.extra_accesses) == (3, 17, 0)
    m.write(0, 17, 64)  # read 17x64 (17 blocks), write 18x64 (18 blocks), still 1536 B
    assert (s.recompressions, s.page_move_accesses, s.page_overflows) == (1, 35, 0)


# ---------------------------------------------------------------------------
# Page-overflow predictor (Fig. 5b)
# ---------------------------------------------------------------------------

PRED = DynamicConfig(expansion=False, repacking=False)


def test_predictor_fires_when_local_and_global_are_high():
    m = _model(PRED, _eights(), _eights())
    m.global_counter = 4
    m.write(0, 0, 64)  # local 1: no -> inflation room
    assert m.page(0).local == 1 and m.page(0).compressed
    m.write(0, 1, 64)  # local 2, global 4: store the page raw at 4 KB
    p, s = m.page(0), m.stats
    assert (p.compressed, p.size, p.local) == (False, 4096, 2)
    # read 256 + 64 B (5 blocks), write all 64 lines raw
    assert (s.raw_conversions, s.page_move_accesses) == (1, 5 + 64)

    m.write(0, 2, 64)  # would have overflowed its old 8 B slot: the prediction paid off
    m.write(1, 0, 64)
    m.write(1, 1, 64)  # page 1 goes raw too, but nothing more grows there
    m.finish()
    assert (s.predictor_tp, s.predictor_fp) == (1, 1)


def test_predictor_waits_for_the_global_counter():
    m = _model(PRED, _eights())
    m.global_counter = 3
    for line in range(3):
        m.write(0, line, 64)
    assert m.page(0).compressed and m.stats.raw_conversions == 0


def test_page_overflow_with_predictor_on_is_a_false_negative():
    m = _model(PRED, _eights(64))
    m.write(0, 0, 64)  # page full, global 0: page overflow, the predictor missed it
    assert (m.stats.page_overflows, m.stats.predictor_fn) == (1, 1)


def test_counters_saturate_and_underflow_decrements_local():
    m = DynamicModel(PRED)
    m.add_page(0, [0] * 64, size=3584)  # plenty of room
    for line in range(5):
        m.write(0, line, 64)
    assert m.page(0).local == 3  # 2-bit saturating
    m.write(0, 10, 0)  # zero line rewritten as zero: no change
    assert m.page(0).local == 3
    m.write(0, 0, 8)  # inflated line becomes smaller: underflow
    assert m.page(0).local == 2
    m.global_counter = 7
    m._bump_global(+1)
    assert m.global_counter == 7  # 3-bit saturating


# ---------------------------------------------------------------------------
# Metadata cache + repacking on eviction
# ---------------------------------------------------------------------------


def test_lru_metadata_cache():
    c = dynamic.MetadataCache(entries=4, ways=2)  # 2 sets
    assert [c.access(p) for p in (0, 2, 0, 4)] == [[], [], [], [2]]  # 2 was LRU in set 0
    assert c.access(1) == [] and c.misses == 4 and c.hits == 1
    assert dynamic.MetadataCache().n_sets == 192  # 96 KB / 64 B / 8 ways


def test_metadata_cache_half_entries_share_a_way():
    # One set of 2 ways = 128 B: four 32 B entries fit, a 64 B one then evicts two.
    c = dynamic.MetadataCache(entries=2, ways=2)
    assert [c.access(p, 32) for p in (0, 1, 2, 3)] == [[], [], [], []]
    assert c.access(4, 64) == [0, 1]
    assert c.access(2, 64) == [3]  # entry grew: 2 (64) + 4 (64) = 128 B


def test_repack_on_eviction_frees_chunks():
    cfg = DynamicConfig(md_cache_entries=1, md_cache_ways=1)
    m = _model(cfg, [32] * 64, _eights())  # page 0: 2048 B
    for line in range(40):
        m.write(0, line, 0)  # 24 x 32 = 768 B of data left -> fits 1024 B
    assert m.page(0).size == 2048 and m.stats.line_underflows == 40
    m.write(1, 0, 8)  # evicts page 0 -> repack: read 2048 B (32), write 768 B (12)
    s = m.stats
    assert (s.repacks, s.page_move_accesses, s.page_underflows) == (1, 44, 1)
    assert m.page(0).size == 1024 and m.page(0).packed == 768


def test_no_repack_unless_a_chunk_is_freed():
    cfg = DynamicConfig(md_cache_entries=1, md_cache_ways=1)
    m = _model(cfg, [32] * 64, _eights())
    m.write(0, 0, 8)  # 2024 B still needs 2048
    m.write(1, 0, 8)
    assert m.stats.repacks == 0 and m.stats.md_evictions == 1


def test_repacking_off_keeps_the_page_and_eviction_resets_local():
    cfg = DynamicConfig(repacking=False, md_cache_entries=1, md_cache_ways=1)
    m = _model(cfg, [32] * 64, _eights())
    for line in range(40):
        m.write(0, line, 0)
    m.page(0).local = 3
    m.write(1, 0, 8)
    assert m.stats.repacks == 0 and m.page(0).size == 2048
    assert m.page(0).local == 0  # the local counter lived in the evicted entry


def test_repacking_recovers_a_predicted_page():
    cfg = DynamicConfig(expansion=False, md_cache_entries=1, md_cache_ways=1)
    m = _model(cfg, _eights(), _eights())
    m.global_counter = 4
    m.write(0, 0, 64)
    m.write(0, 1, 64)  # raw
    m.write(0, 0, 8)
    m.write(0, 1, 8)  # data compresses again
    m.write(1, 0, 8)  # evict page 0: no more overflows -> false positive, then repack
    s = m.stats
    assert (s.predictor_fp, s.repacks) == (1, 1)
    assert m.page(0).compressed and m.page(0).size == 512


# ---------------------------------------------------------------------------
# Split accesses, ratio over time
# ---------------------------------------------------------------------------


def test_split_line_written_in_place_costs_one_extra_access():
    m = _model(IR_ONLY, [32, 64] + [0] * 62)  # line 1 spans [32, 96)
    m.write(0, 1, 64)
    m.write(0, 0, 32)
    assert m.stats.split_accesses == 1


def test_ratio_over_time():
    m = DynamicModel(IR_EXP, sample_every=2)
    m.add_page(0, [0] * 64)
    m.add_static(pages=1, page_bytes=4096)  # one untouched raw page
    assert m.ratio() == pytest.approx(2.0)
    m.write(0, 0, 64)
    m.write(0, 1, 64)  # 512 B allocated
    assert m.ratio() == pytest.approx(8192 / 4608)
    assert [w for w, _, _ in m.stats.ratio_series] == [0, 2]


# ---------------------------------------------------------------------------
# Data level: replaying a trace directory
# ---------------------------------------------------------------------------


def _bad_line():
    return os.urandom(64)


def test_writeback_compresses_the_new_data():
    m = DynamicModel(IR_EXP)
    m.add_page(0, [0] * 64)
    m.writeback(trace.Writeback(1, 64 * 3, _bad_line()))
    assert m.page(0).cur[3] == 64 and m.stats.inflated_lines == 1


def test_replay_zero_pages_streamed_with_everything_on(tmp_path):
    """§IV-B2's example end to end, from a trace directory, all optimisations on.

    Page 0: expansions at lines 0, 8, 16 (global 3); line 17 finds the 17 pointers
    full -> recompress 17x64 -> 18x64 B in the same 1536 B (17 + 18 = 35 accesses);
    lines 18-23 inflate; line 24 expands to 2048 B (global 4); line 25 makes
    local 3 + global 4 -> raw: read 18x64 + 7x64 B (25) + write 64 = 89.
    Page 1: line 0 expands (global 5), line 1 -> raw: read 64 B (1) + 64 = 65.
    Every later write would have overflowed an empty slot: both predictions pay off.
    """
    snap, recs = trace.zero_then_incompressible(pages=2, seed=3)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    s = dynamic.replay(d, DynamicConfig())
    assert (s.writebacks, s.line_overflows) == (128, 26 + 2)
    assert (s.expansions, s.inflated_lines, s.recompressions, s.raw_conversions) == (5, 25, 1, 2)
    assert (s.page_move_accesses, s.extra_accesses) == (35 + 89 + 65, 189)
    assert (s.predictor_tp, s.predictor_fp, s.predictor_fn) == (2, 0, 0)
    assert (s.ratio_start, s.ratio_end) == (float("inf"), 1.0)


def test_replay_skips_pages_without_writebacks(tmp_path):
    snap = bytes(4096) + random.Random(0).randbytes(4096)
    d = trace.write_trace(tmp_path / "t", snap, [trace.Writeback(1, 0, bytes(64))])
    m = dynamic.load(trace.load_trace(d), DynamicConfig())
    assert list(m.pages) == [0]  # only the written page has full state
    assert m.ratio() == pytest.approx(2.0)  # 8192 / (0 + 4096 raw)


def test_writeback_outside_the_snapshot_starts_from_a_zero_page(tmp_path):
    d = trace.write_trace(tmp_path / "t", bytes(4096), [trace.Writeback(1, 8192, _bad_line())])
    stats = dynamic.replay(d, DynamicConfig())
    assert stats.writebacks == 1 and stats.expansions == 1


def test_fig6_steps_follow_the_paper(tmp_path):
    snap, recs = trace.random_rewrites(pages=16, writes=2048, seed=0)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    rows = dynamic.fig6(d)
    steps8 = [r["step"] for r in rows if r["bar"] == "8 sizes"]
    steps4 = [r["step"] for r in rows if r["bar"] == "4 sizes"]
    assert steps8 == ["baseline", "+aligned_bins", "+predictor", "+expansion", "+md_cache_opt"]
    assert steps4 == ["baseline", "+aligned_bins", "+predictor", "+md_cache_opt"]  # no expansion
    fig7 = [r["step"] for r in rows if r["bar"] == "Fig. 7"]
    assert fig7 == ["no repacking", "repacking"]
    r8 = {r["step"]: r for r in rows if r["bar"] == "8 sizes"}
    # 0/8/32/64 bins split fewer lines than 0/22/44/64 (§IV-B1).
    assert r8["+aligned_bins"]["split_accesses"] < r8["baseline"]["split_accesses"]
    # All optimisations together beat the baseline.
    assert r8["+md_cache_opt"]["total_extra"] < r8["baseline"]["total_extra"]


def test_fig7_repacking_recovers_lost_compression():
    """Page 0 (2048 B) loses 40 of its 64 lines: 768 B of data would fit 1024 B.
    Without repacking it keeps 2048 B; with it, evicting page 0 shrinks it."""
    steps = {step: cfg for bar, step, cfg in dynamic.fig6_steps() if bar == "Fig. 7"}
    out = {}
    for name, cfg in steps.items():
        m = _model(replace(cfg, md_cache_entries=1, md_cache_ways=1), [32] * 64, _eights())
        for line in range(40):
            m.write(0, line, 0)
        m.write(1, 0, 8)  # evicts page 0
        out[name] = m.finish()
    off, on = out["no repacking"], out["repacking"]
    assert off.ratio_ideal == on.ratio_ideal == pytest.approx(8192 / (1024 + 512))
    assert off.ratio_end == pytest.approx(8192 / (2048 + 512)) and off.ratio_loss_pct > 0
    assert on.ratio_end == on.ratio_ideal and on.ratio_loss_pct == 0


def test_sequential_stream_gains_from_the_predictor(tmp_path):
    # Zero pages filled with incompressible lines in order (§IV-B2): the predictor helps.
    snap, recs = trace.zero_then_incompressible(pages=8, seed=0)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    r8 = {r["step"]: r for r in dynamic.fig6(d) if r["bar"] == "8 sizes"}
    assert r8["+predictor"]["extra_accesses"] < r8["+aligned_bins"]["extra_accesses"]


def test_replay_lines_becoming_compressible_repack_on_eviction(tmp_path):
    """Two random (raw) pages zeroed line by line. Page 1's first write evicts page 0
    from a 1-entry metadata cache: all its lines are now 0 B, so it repacks to a
    zero page (read 4096 B = 64 accesses, write nothing). Page 1 stays raw."""
    snap, recs = trace.becoming_compressible(pages=2, seed=0)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    cfg = DynamicConfig(md_cache_entries=1, md_cache_ways=1)
    s = dynamic.replay(d, cfg)
    assert (s.line_underflows, s.line_overflows, s.md_evictions) == (128, 0, 1)
    assert (s.repacks, s.page_underflows, s.page_move_accesses) == (1, 1, 64)
    assert (s.ratio_start, s.ratio_end) == (1.0, 2.0)
    off = dynamic.replay(d, replace(cfg, repacking=False))
    assert (off.repacks, off.extra_accesses, off.ratio_end) == (0, 0, 1.0)


def test_cli_single_run_with_ratio_series(tmp_path):
    snap, recs = trace.zero_then_incompressible(pages=2, seed=0)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    args = [str(d), "--out", str(tmp_path / "o"), "-q", "--no-predictor", "--sample-every", "32"]
    assert dynamic.main(args) == 0
    rows = (tmp_path / "o" / "t.dynamic.csv").read_text().splitlines()
    assert len(rows) == 2 and rows[0].startswith("config,writebacks")
    series = (tmp_path / "o" / "t.ratio.csv").read_text().splitlines()
    assert series[0] == "writeback,cycle,ratio"
    assert [int(r.split(",")[0]) for r in series[1:]] == [0, 32, 64, 96, 128]


def test_cli_errors(tmp_path):
    assert dynamic.main(["--out", str(tmp_path), "-q"]) == 2  # nothing to do
    assert dynamic.main([str(tmp_path / "missing"), "--out", str(tmp_path), "-q"]) == 2
    assert dynamic.main(["--build-trace", str(tmp_path / "a.bin"), "-q"]) == 2  # needs 2 dumps


def test_cli_writes_fig6_csv(tmp_path):
    snap, recs = trace.zero_then_incompressible(pages=2, seed=0)
    d = trace.write_trace(tmp_path / "t", snap, recs)
    assert dynamic.main([str(d), "--out", str(tmp_path / "o"), "-q", "--fig6"]) == 0
    text = (tmp_path / "o" / "t.fig6.csv").read_text()
    assert text.startswith("bar,step,") and "+md_cache_opt" in text


def test_cli_build_trace(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(bytes(4096))
    b.write_bytes(b"\x01" * 64 + bytes(4032))
    out = tmp_path / "tr"
    assert dynamic.main(["--build-trace", str(a), str(b), "--out", str(out), "-q"]) == 0
    assert (out / "writebacks.bin").stat().st_size == 80


# ---------------------------------------------------------------------------
# Per-config bins and page sizes, metadata accesses, reads, ideal ratio (Fig. 6/7)
# ---------------------------------------------------------------------------


def test_each_config_bins_with_its_own_bins(tmp_path):
    line = bytes([0xAB] * 2) + bytes(62)  # 119 bits = 15 B: bin 22 (0/22/44/64) vs 32 (0/8/32/64)
    d = trace.write_trace(tmp_path / "t", bytes(4096), [trace.Writeback(1, 0, line)])
    prior = DynamicConfig(bins=(0, 22, 44, 64))
    t = trace.load_trace(d)
    m_prior, m_cmp = dynamic.load_many(t, [prior, DynamicConfig()])
    for m in (m_prior, m_cmp):
        m.writeback(trace.Writeback(1, 0, line))
    assert (m_prior.page(0).cur[0], m_cmp.page(0).cur[0]) == (22, 32)


def test_each_config_uses_its_own_page_sizes():
    four = DynamicConfig(page_sizes=(512, 1024, 2048, 4096))
    sizes = [32] * 40 + [0] * 24  # 1280 B packed
    assert DynamicModel(DynamicConfig()).add_page(0, sizes).size == 1536
    assert DynamicModel(four).add_page(0, sizes).size == 2048


def test_metadata_miss_costs_one_access():
    m = _model(IR_ONLY, _eights(), _eights())
    m.write(0, 40, 8)
    m.write(0, 41, 8)  # hit
    m.write(1, 40, 8)
    s = m.stats
    assert (s.md_accesses, s.extra_accesses, s.total_extra) == (2, 0, 2)
    assert s.total_extra_pct == pytest.approx(100 * 2 / 3)


def test_half_entries_keep_more_raw_pages_cached():
    raw = [64] * 64
    for half, misses in ((False, 8), (True, 4)):
        cfg = replace(IR_ONLY, md_cache_entries=2, md_cache_ways=2, md_half_entries=half)
        m = _model(cfg, raw, raw, raw, raw)
        for _ in range(2):
            for p in range(4):
                m.write(p, 0, 64)
        assert m.stats.md_accesses == misses


def test_read_of_a_split_line_costs_an_extra_access():
    # 0/22/44/64-style sizes: line 2 sits at 44..87, across the 64 B boundary.
    m = _model(IR_ONLY, [22, 22, 44] + [0] * 61)
    m.read(0, 2)
    m.read(0, 0)
    s = m.stats
    assert (s.reads, s.split_accesses, s.md_accesses, s.accesses) == (2, 1, 1, 2)


def test_ideal_ratio_is_a_fresh_repack_of_the_final_data():
    m = _model(IR_ONLY, [32] * 64)  # 2048 B
    for line in range(64):
        m.write(0, line, 0)  # all lines now zero, page not repacked
    s = m.finish()
    assert (s.ratio_end, s.ratio_ideal) == (2.0, float("inf"))


def test_replay_merges_reads_by_cycle(tmp_path):
    d = trace.write_trace(tmp_path / "t", bytes(4096), [trace.Writeback(5, 0, bytes(64))])
    trace.write_reads(d / "reads.bin", [trace.Read(1, 64), trace.Read(9, 128)])
    s = dynamic.replay(d, DynamicConfig())
    assert (s.writebacks, s.reads, s.accesses) == (1, 2, 3)


def test_trace_without_snapshot_starts_from_zeros(tmp_path):
    """gem5 traces from instruction 0 (#5) have no snapshot.bin: initial_memory = "zeros"."""
    d = tmp_path / "t"
    d.mkdir()
    trace.write_writebacks(d / "writebacks.bin", [trace.Writeback(10, 8192, _bad_line())])
    (d / "trace.json").write_text('{"initial_memory": "zeros"}')
    t = trace.load_trace(d)
    assert t.snapshot is None
    s = dynamic.replay(d, DynamicConfig())
    assert (s.writebacks, s.expansions) == (1, 1)
    with pytest.raises(FileNotFoundError):  # no snapshot and no "zeros": still an error
        (d / "trace.json").write_text("{}")
        trace.load_trace(d)
