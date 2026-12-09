"""Validate the static Compresso model against the papers (#7).

Runs the BPC + page model over the benchmark memory dumps collected by
scripts/collect_bench_dumps.py and compares with the Compresso paper:

- Fig. 2 (p3): compression ratio per benchmark, BPC with LinePack / LCP-packing
  (paper values in scripts/paper/fig2_compresso.csv, read from the PDF).
- 1.85x average with 8 page sizes, 1.59x with 4 (§I, §IV-A1).
- 8 vs 4 line sizes: 1.82x vs 1.59x (§IV-A1).
- Split-access lines: 3.2% with 0/8/32/64 B bins vs 30.9% with 0/22/44/64 B,
  for a 0.25% compression loss (§IV-B1).
- Keeping lines aligned with holes instead: 23% compression loss (§IV-A2).
- Compressing with and without the DBX transform: 13% more memory saved than
  baseline BPC (§I).
- Uncompressed baseline: exactly 1.0x (sanity check of the ratio maths).

Every line is compressed twice (with / without Compresso's no-transform path);
all bin and page variants are derived from those two sizes, so one pass gives
every check. Pages are split across worker processes.

Writes results/validation_wN.md and results/validation_wN.csv (N = --word-bits).

Usage:
  python scripts/validate_vs_paper.py [--dumps 'data/bench/*.t1.bin'] [--jobs N]
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import mmap
import os
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from compresso import bpc
from compresso.page import PAGE_SIZES_4, PageConfig, pack_page

ROOT = Path(__file__).resolve().parent.parent
LINE = 64
PAGE = 4096
NLINES = PAGE // LINE

BINS_4 = (0, 8, 32, 64)  # Compresso (alignment-friendly)
BINS_22 = (0, 22, 44, 64)  # prior work (LCP / Pekhimenko)
BINS_8 = (0, 8, 16, 24, 32, 40, 48, 64)  # our choice: the paper doesn't list its 8 sizes

# BPC configs; word_bits is set per run (--word-bits) through _init_worker.
CFG_TNT = bpc.COMPRESSO  # with + without transform, keep the smaller (Compresso)
CFG_DBX = replace(bpc.COMPRESSO, try_no_transform=False)  # baseline BPC, DBX only


def _init_worker(word_bits: int) -> None:
    global CFG_TNT, CFG_DBX
    CFG_TNT = replace(bpc.COMPRESSO, word_bits=word_bits)
    CFG_DBX = replace(CFG_TNT, try_no_transform=False)
PC8 = PageConfig()
PC4 = PageConfig(page_sizes=PAGE_SIZES_4)
PC8_LCP = PageConfig(packing="lcp")

# Variants: name -> (which compressed size, bins, page config or "aligned")
VARIANTS = {
    "lp8": ("tnt", BINS_4, PC8),  # Compresso
    "lp4pages": ("tnt", BINS_4, PC4),
    "lcp8": ("tnt", BINS_4, PC8_LCP),
    "lp8_bins22": ("tnt", BINS_22, PC8),
    "lp8_bins8": ("tnt", BINS_8, PC8),
    "lp8_aligned": ("tnt", BINS_22, "aligned"),  # holes so no line crosses 64 B
    "lp8_dbx_only": ("dbx", BINS_4, PC8),  # baseline BPC
}


def _bin(nonzero: bool, bits: int, bins: tuple[int, ...]) -> int:
    if not nonzero:
        return 0
    need = -(-bits // 8)
    return next((b for b in bins if b and b >= need), bins[-1])


def _aligned_packed(sizes: list[int]) -> int:
    """LinePack with holes: a line that would cross a 64 B boundary starts at the next one."""
    at = 0
    for s in sizes:
        if s and at // LINE != (at + s - 1) // LINE:
            at = -(-at // LINE) * LINE
        at += s
    return at


def _round8(packed: int) -> int:
    return 0 if packed <= 0 else min(-(-packed // 512) * 512, PAGE)


def _work(args: tuple[str, int, int]) -> dict:
    """Process pages [p0, p1) of one dump; return integer totals."""
    path, p0, p1 = args
    t: Counter = Counter()
    hist: Counter = Counter()
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        for p in range(p0, p1):
            page = mm[p * PAGE : (p + 1) * PAGE]
            t["pages"] += 1
            if not any(page):
                t["zero_pages"] += 1
                hist[0] += 1
                continue  # 0 B in every variant, no split lines
            lines = [page[i : i + LINE] for i in range(0, PAGE, LINE)]
            nz = [any(line) for line in lines]
            tnt = [bpc.compress_line(line, CFG_TNT)[1] if z else 0 for line, z in zip(lines, nz)]
            dbx = [bpc.compress_line(line, CFG_DBX)[1] if z else 0 for line, z in zip(lines, nz)]
            bits = {"tnt": tnt, "dbx": dbx}
            t["unbinned_bytes"] += sum(min(-(-b // 8), LINE) for b in tnt)
            for name, (which, bins, pc) in VARIANTS.items():
                sizes = [_bin(z, b, bins) for z, b in zip(nz, bits[which])]
                t[f"{name}.line_bytes"] += sum(sizes)  # before page rounding (Fig. 2 level)
                if pc == "aligned":
                    t[f"{name}.page_bytes"] += _round8(_aligned_packed(sizes))
                    continue
                pp = pack_page(sizes, pc, LINE)
                t[f"{name}.page_bytes"] += pp.size
                t[f"{name}.packed_bytes"] += pp.packed_bytes if pp.compressed else PAGE
                t[f"{name}.split"] += pp.split_lines
                t[f"{name}.uncompressed_pages"] += not pp.compressed
                if name == "lp8":
                    hist[pp.size] += 1
    t["hist"] = dict(hist)
    return dict(t)


def run_dump(path: Path, pool: ProcessPoolExecutor, pages_per_task: int) -> dict:
    n_pages = path.stat().st_size // PAGE
    tasks = [(str(path), a, min(a + pages_per_task, n_pages))
             for a in range(0, n_pages, pages_per_task)]  # fmt: skip
    total: Counter = Counter()
    hist: Counter = Counter()
    for part in pool.map(_work, tasks):
        hist.update(part.pop("hist"))
        total.update(part)
    total = dict(total)
    total["hist"] = dict(hist)
    return total


def metrics(t: dict) -> dict:
    """Ratios and percentages for one dump from its totals."""
    orig = t["pages"] * PAGE
    lines = t["pages"] * NLINES
    md = t["pages"] * 64

    def r(x: int) -> float:
        return orig / x if x else float("inf")

    m = {
        "pages": t["pages"],
        "mib": round(orig / 2**20, 1),
        "zero_page_pct": 100 * t.get("zero_pages", 0) / t["pages"],
        "line_ratio": r(t.get("lp8.line_bytes", 0)),  # binned lines, no page rounding
        "line_ratio_unbinned": r(t.get("unbinned_bytes", 0)),
        "lcp_line_ratio": r(t.get("lcp8.packed_bytes", 0)),  # LCP slots + exceptions
        "page_ratio": r(t.get("lp8.page_bytes", 0)),  # Compresso
        "page_ratio_md": r(t.get("lp8.page_bytes", 0) + md),
        "page_ratio_4sizes": r(t.get("lp4pages.page_bytes", 0)),
        "page_ratio_lcp": r(t.get("lcp8.page_bytes", 0)),
        "page_ratio_bins8": r(t.get("lp8_bins8.page_bytes", 0)),
        "page_ratio_bins22": r(t.get("lp8_bins22.page_bytes", 0)),
        "page_ratio_aligned22": r(t.get("lp8_aligned.page_bytes", 0)),
        "page_ratio_dbx_only": r(t.get("lp8_dbx_only.page_bytes", 0)),
        "split_pct_bins4": 100 * t.get("lp8.split", 0) / lines,
        "split_pct_bins22": 100 * t.get("lp8_bins22.split", 0) / lines,
        "uncompressed_page_pct": 100 * t.get("lp8.uncompressed_pages", 0) / t["pages"],
        "hist": t["hist"],
    }
    nz_lines = lines - t.get("zero_pages", 0) * NLINES
    m["split_pct_bins4_nonzero"] = 100 * t.get("lp8.split", 0) / nz_lines if nz_lines else 0.0
    m["split_pct_bins22_nonzero"] = 100 * t.get("lp8_bins22.split", 0) / nz_lines if nz_lines else 0.0
    return m


def uncompressed_baseline(path: Path) -> float:
    """Every line stored raw (64 B): the ratio maths must give exactly 1.0."""
    pages = path.stat().st_size // PAGE
    total = sum(pack_page([LINE] * NLINES, PC8, LINE).size for _ in range(pages))
    return pages * PAGE / total


def load_paper() -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    with open(ROOT / "scripts/paper/fig2_compresso.csv") as f:
        rows = [line for line in f if not line.startswith("#")]
    fig2 = {r["benchmark"]: {k: float(v) for k, v in r.items() if k != "benchmark"}
            for r in csv.DictReader(rows)}  # fmt: skip
    specs = []
    for cfg in ("benchmarks.json", "spec2006.json"):  # spec2006.json: gen_spec2006.py, if present
        if (ROOT / "scripts/bench" / cfg).is_file():
            specs += json.loads((ROOT / "scripts/bench" / cfg).read_text())["benchmarks"]
    return fig2, {s["name"]: s.get("paper", "") for s in specs}


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def gmean(xs: list[float]) -> float:
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else float("nan")


def pct(a: float, b: float) -> str:
    """Change from b to a, in %."""
    return f"{100 * (a / b - 1):+.1f}%"


def col_of(res: dict[str, dict], k: str) -> list[float]:
    return [res[n][k] for n in sorted(res)]


def notes(res: dict[str, dict], fig2: dict, paper_name: dict[str, str]) -> str:
    """Notes section: zeusmp's pull on the averages, and Graph500 head to head."""
    out = ["## Notes\n"]
    names = sorted(res)
    z = [n for n in names if paper_name.get(n) == "zeusmp"]
    if z:
        p_all = [fig2[b]["bpc_linepack"] for b in fig2 if b != "Average"]
        p_noz = [fig2[b]["bpc_linepack"] for b in fig2 if b not in ("Average", "zeusmp")]
        o_all = [res[n]["line_ratio"] for n in names]
        o_noz = [res[n]["line_ratio"] for n in names if n not in z]
        out += [
            ("**zeusmp skews the paper's average.** Its Fig. 2 bar is "
            f"{fig2['zeusmp']['bpc_linepack']:.2f} (clipped at 4 and labelled 7), over 3x any other "
            f"benchmark; ours is {res[z[0]]['line_ratio']:.2f}. BPC+LinePack, Fig. 2 level:\n"),
            "| | All | Without zeusmp |",
            "|---|---|---|",
            f"| Paper | {mean(p_all):.3f} | {mean(p_noz):.3f} |",
            f"| Ours | {mean(o_all):.3f} | {mean(o_noz):.3f} |",
            f"| Gap | {pct(mean(o_all), mean(p_all))} | {pct(mean(o_noz), mean(p_noz))} |\n",
            ("Without zeusmp the paper's Fig. 2 average happens to be 1.849, but the 1.85x "
             "headline is a different number: page level with 8 page sizes (§IV-A1), compared "
             "below.\n"),
        ]  # fmt: skip
    pz = [n for n in names if n not in z]
    out += [
        ("**Compresso's headline is page level** (§IV-A1: \"8 page sizes can achieve an average "
        "compression ratio of 1.85, but 4 page sizes only reach 1.59\"). Lines packed with "
        "LinePack, then rounded up to a 512 B page size:\n"),
        "| | Paper | Ours (arith.) | Gap | Ours without zeusmp |",
        "|---|---|---|---|---|",
        (f"| LinePack + 8 page sizes (Compresso) | 1.85 | {mean(col_of(res, 'page_ratio')):.3f} | "
        f"{pct(mean(col_of(res, 'page_ratio')), 1.85)} | {mean([res[n]['page_ratio'] for n in pz]):.3f} |"),
        (f"| ... + 64 B metadata per page | not stated | {mean(col_of(res, 'page_ratio_md')):.3f} | "
        f"{pct(mean(col_of(res, 'page_ratio_md')), 1.85)} | {mean([res[n]['page_ratio_md'] for n in pz]):.3f} |"),
        (f"| LinePack + 4 page sizes | 1.59 | {mean(col_of(res, 'page_ratio_4sizes')):.3f} | "
        f"{pct(mean(col_of(res, 'page_ratio_4sizes')), 1.59)} | "
        f"{mean([res[n]['page_ratio_4sizes'] for n in pz]):.3f} |"),
        (f"| Fig. 2 level (no page rounding), reference | 2.03 | {mean(col_of(res, 'line_ratio')):.3f} | "
        f"{pct(mean(col_of(res, 'line_ratio')), 2.03)} | {mean([res[n]['line_ratio'] for n in pz]):.3f} |\n"),
        ("Page rounding costs the paper 2.03 -> 1.85 (-8.5%) and us "
        f"{mean(col_of(res, 'line_ratio')):.2f} -> {mean(col_of(res, 'page_ratio')):.2f} "
        f"({pct(mean(col_of(res, 'page_ratio')), mean(col_of(res, 'line_ratio')))}). The paper gives only "
        "the page-level average, so zeusmp can't be removed from its side; its zeusmp is about 2x "
        "ours, so its 1.85 is likely lifted more by zeusmp than ours. The paper doesn't say whether "
        "1.85 includes the 64 B metadata.\n"),
    ]  # fmt: skip
    g = [n for n in names if paper_name.get(n) == "Graph500"]
    if g:
        m, p = res[g[0]], fig2["Graph500"]
        out += [
            ("**Graph500, same program as the paper** (paper values are exact: the figure's bars "
            "sit on 2-decimal values):\n"),
            "| Metric | Paper | Ours | Diff |",
            "|---|---|---|---|",
            (f"| BPC + LinePack (Fig. 2) | {p['bpc_linepack']:.2f} | {m['line_ratio']:.3f} | "
            f"{pct(m['line_ratio'], p['bpc_linepack'])} |"),
            (f"| BPC + LCP (Fig. 2) | {p['bpc_lcp']:.2f} | {m['lcp_line_ratio']:.3f} | "
            f"{pct(m['lcp_line_ratio'], p['bpc_lcp'])} |"),
            f"| BDI + LinePack / LCP | {p['bdi_linepack']:.2f} / {p['bdi_lcp']:.2f} | - | needs #9 |",
            (f"| Page ratio, 8 sizes (with metadata) | - | {m['page_ratio']:.3f} "
            f"({m['page_ratio_md']:.3f}) | |"),
            f"| Pages stored uncompressed | - | {m['uncompressed_page_pct']:.1f}% | |\n",
        ]  # fmt: skip
    return "\n".join(out)


def report(
    res: dict[str, dict], fig2: dict, paper_name: dict[str, str], base: float, secs: float,
    word_bits: int,
) -> str:
    names = sorted(res)
    def col(k: str) -> list[float]:
        return [res[n][k] for n in names]

    pa = fig2["Average"]
    L = []
    w = L.append
    w(f"# Validation against the Compresso paper (static model, BPC word_bits={word_bits})\n")
    w(f"Generated by `scripts/validate_vs_paper.py` in {secs / 60:.1f} min on "
      f"{len(names)} benchmark dumps ({sum(col('mib')):.0f} MiB). "
      "Dumps: `scripts/collect_bench_dumps.py` (resident private writable pages of each "
      "benchmark process, mid-run). Paper values: `scripts/paper/fig2_compresso.csv` "
      "(Fig. 2, read from the PDF's vector drawing) and the text.\n")  # fmt: skip
    w("Our workloads are not the paper's (3 of its benchmarks plus open stand-ins for SPEC "
      "programs, a few seconds into the run rather than at CompressPoints), so we check "
      "**ballpark and direction**, not exact numbers.\n")  # fmt: skip

    w("## Fig. 2: compression ratio per benchmark\n")
    w("`line` = binned lines packed with no page rounding (what Fig. 2 plots: its BPC+LinePack "
      "average is 2.02 vs the 1.85x headline). `page` = after rounding to 512 B page sizes "
      "(Compresso's real allocation). BDI bars need #9.\n")  # fmt: skip
    w("| Ours | Paper bar | Ours BPC+LinePack (line / page) | Paper BPC+LinePack | "
      "Ours BPC+LCP (line / page) | Paper BPC+LCP |")
    w("|---|---|---|---|---|---|")
    for n in names:
        m, pn = res[n], paper_name.get(n, "")
        p = fig2.get(pn, {})
        w(f"| {n} | {pn or '-'} | {m['line_ratio']:.2f} / {m['page_ratio']:.2f} | "
          f"{p.get('bpc_linepack', float('nan')):.2f} | {m['lcp_line_ratio']:.2f} / "
          f"{m['page_ratio_lcp']:.2f} | {p.get('bpc_lcp', float('nan')):.2f} |")  # fmt: skip
    w(f"| **Average (arith.)** | Average | {mean(col('line_ratio')):.2f} / "
      f"{mean(col('page_ratio')):.2f} | {pa['bpc_linepack']:.2f} | "
      f"{mean(col('lcp_line_ratio')):.2f} / {mean(col('page_ratio_lcp')):.2f} | "
      f"{pa['bpc_lcp']:.2f} |")  # fmt: skip
    w(f"| **Geomean** | | {gmean(col('line_ratio')):.2f} / {gmean(col('page_ratio')):.2f} | "
      f"1.85 (geomean of the bars) | {gmean(col('lcp_line_ratio')):.2f} / "
      f"{gmean(col('page_ratio_lcp')):.2f} | 1.62 |\n")  # fmt: skip

    lcp_loss = mean([res[n]["page_ratio_lcp"] / res[n]["page_ratio"] for n in names])
    lcp_loss_line = mean(col("lcp_line_ratio")) / mean(col("line_ratio"))  # Fig. 2 level
    rows = [
        ("Uncompressed baseline", "1.0x (sanity)", f"{base:.4f}x", "exact" if base == 1.0 else "**WRONG**"),
        ("Compresso page ratio, 8 page sizes (avg)", "1.85x", (f"{mean(col('page_ratio')):.2f}x arith., "
         f"{gmean(col('page_ratio')):.2f}x geomean"), ""),
        ("**Effective memory capacity increase**", "+85% (§I: \"increases the effective memory capacity by 85%\")",
         (f"+{100 * (mean(col('page_ratio')) - 1):.0f}% "
         f"(+{100 * (mean(col('page_ratio_md')) - 1):.0f}% counting metadata)"),
         "capacity gain = page ratio - 1: memory holds ratio x as much data"),
        ("... with 64 B metadata per page", "(1.6% overhead)", f"{mean(col('page_ratio_md')):.2f}x", ""),
        ("4 page sizes (512 B/1 K/2 K/4 K)", "1.59x", f"{mean(col('page_ratio_4sizes')):.2f}x",
         pct(mean(col('page_ratio_4sizes')), mean(col('page_ratio'))) + " vs 8 sizes (paper -14%)"),
        ("8 line sizes (0,8,16,24,32,40,48,64)", "1.82x (vs 1.59x for 4)",
         f"{mean(col('page_ratio_bins8')):.2f}x", pct(mean(col('page_ratio_bins8')), mean(col('page_ratio'))) +
         " vs 4 line sizes (paper +14%)"),
        ("LCP-packing vs LinePack (BPC)", "-13% (Fig. 2 bars: -12.4%)", pct(lcp_loss_line, 1.0),
         f"Fig. 2 level (avg line ratios); after 512 B page rounding {pct(lcp_loss, 1.0)}"),
        ("Bins 0/22/44/64 vs 0/8/32/64: compression", "+0.25% for 0/22/44/64",
         pct(mean(col('page_ratio_bins22')), mean(col('page_ratio'))), ""),
        ("Split-access lines, 0/8/32/64", "3.2%", (f"{mean(col('split_pct_bins4')):.1f}% "
         f"({mean(col('split_pct_bins4_nonzero')):.1f}% of lines in non-zero pages)"), ""),
        ("Split-access lines, 0/22/44/64", "30.9%", (f"{mean(col('split_pct_bins22')):.1f}% "
         f"({mean(col('split_pct_bins22_nonzero')):.1f}% of lines in non-zero pages)"), ""),
        ("Aligned with holes (0/22/44/64) vs packed", "-23%",
         pct(mean(col('page_ratio_aligned22')), mean(col('page_ratio_bins22'))), ""),
        ("With + without transform vs DBX only", "+13% memory saved",
         pct(mean(col('page_ratio')), mean(col('page_ratio_dbx_only'))) + " ratio",
         "memory saved: " + pct(1 - 1 / mean(col('page_ratio')), 1 - 1 / mean(col('page_ratio_dbx_only')))),
    ]  # fmt: skip
    w("## Paper claims\n")
    w("Averages are arithmetic means over our benchmarks, as in the paper's Fig. 2.\n")
    w("| Check | Paper | Ours | Note |")
    w("|---|---|---|---|")
    for r in rows:
        w("| " + " | ".join(r) + " |")
    w("")

    w(notes(res, fig2, paper_name))
    w("## Per benchmark detail\n")
    keys = ["mib", "zero_page_pct", "line_ratio_unbinned", "line_ratio", "page_ratio",
            "page_ratio_md", "page_ratio_4sizes", "page_ratio_bins8", "page_ratio_bins22",
            "page_ratio_dbx_only", "split_pct_bins4", "split_pct_bins22", "uncompressed_page_pct"]  # fmt: skip
    w("| benchmark | " + " | ".join(keys) + " |")
    w("|---|" + "---|" * len(keys))
    for n in names:
        w(f"| {n} | " + " | ".join(f"{res[n][k]:.2f}" for k in keys) + " |")
    w("")
    w("Page-size histogram (Compresso, bytes:pages):\n")
    for n in names:
        h = res[n]["hist"]
        w(f"- {n}: " + ", ".join(f"{int(k)}:{v}" for k, v in sorted(h.items(), key=lambda kv: int(kv[0]))))
    w("")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--dumps", nargs="+", default=[str(ROOT / "data/bench/*.t1.bin")], help="glob(s) of dumps"
    )
    ap.add_argument("--out", default=str(ROOT / "results"))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--pages-per-task", type=int, default=1024)
    ap.add_argument("--word-bits", type=int, choices=[8, 16, 32, 64], default=64,
                    help="BPC word size (default 64: CPU data; Compresso default 16 fits fp16)")
    args = ap.parse_args(argv)

    dumps = sorted({Path(p) for g in args.dumps for p in glob.glob(g)})
    if not dumps:
        print(f"validate_vs_paper: no dumps match {args.dumps}; run "
              "scripts/bench/build.sh and scripts/collect_bench_dumps.py first", file=sys.stderr)  # fmt: skip
        return 1
    fig2, paper_name = load_paper()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    res: dict[str, dict] = {}
    with ProcessPoolExecutor(args.jobs, initializer=_init_worker, initargs=(args.word_bits,)) as pool:
        for d in dumps:
            t1 = time.monotonic()
            name = d.name.split(".")[0]
            res[name] = metrics(run_dump(d, pool, args.pages_per_task))
            print(f"{name:12} {res[name]['mib']:8.1f} MiB  line {res[name]['line_ratio']:.3f}  "
                  f"page {res[name]['page_ratio']:.3f}  ({time.monotonic() - t1:.0f} s)",
                  file=sys.stderr)  # fmt: skip
    base = uncompressed_baseline(dumps[0])
    secs = time.monotonic() - t0

    stem = f"validation_w{args.word_bits}"
    with open(out / f"{stem}.csv", "w", newline="") as f:
        keys = [k for k in next(iter(res.values())) if k != "hist"]
        w = csv.writer(f)
        w.writerow(["benchmark", "paper_benchmark", *keys,
                    "paper_bpc_linepack", "paper_bpc_lcp", "paper_bdi_linepack", "paper_bdi_lcp"])  # fmt: skip
        for n, m in sorted(res.items()):
            p = fig2.get(paper_name.get(n, ""), {})
            w.writerow([n, paper_name.get(n, ""), *(round(m[k], 4) for k in keys),
                        *(p.get(k, "") for k in ("bpc_linepack", "bpc_lcp", "bdi_linepack", "bdi_lcp"))])  # fmt: skip
    (out / f"{stem}.md").write_text(report(res, fig2, paper_name, base, secs, args.word_bits))
    print(f"wrote {out / stem}.md and .csv", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
