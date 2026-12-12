"""Snapshot timing: wall-clock dumps vs SimPoint dumps, then their averages vs Fig. 2 (#7).

Reads results/fig2_30_t0, results/fig2_30 (t1) and results/fig2_30_t2 validation_w64.csv
(from scripts/validate_vs_paper.py) and the SimPoint dumps in results/insn/pinpoints
(from scripts/collect_insn_dumps.py, weighted as in scripts/insn_summary.py, sjeng's
setup-phase p0 left out). Only benchmarks with SimPoint dumps are plotted.

  python scripts/plot_snapshots.py

Writes to results/summary/img/:
  fig2_wallclock_vs_simpoints_w64.png  per benchmark: mean of the 3 wall-clock dumps next to
                                       the SimPoint-weighted mean
  fig2_snapshot_averages_w64.png       the averages of those two next to the paper's average
                                       over the same benchmarks
Ratios are binned lines before 512 B page rounding (what Fig. 2 plots).
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from insn_summary import load, wmean  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results/summary/img"
WALL, PAPER, SIMPT = "#257de0", "#f47230", "#00b894"  # categorical slots 1-3 (validated all-pairs)
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"
DUMPS = ("fig2_30_t0", "fig2_30", "fig2_30_t2")
PANELS = [("BPC + LinePack (Compresso)", "line_ratio", "paper_bpc_linepack"),
          ("BPC + LCP-packing (prior work)", "lcp_line_ratio", "paper_bpc_lcp")]  # fmt: skip


def read(d: str) -> dict[str, dict]:
    with open(ROOT / "results" / d / "validation_w64.csv") as f:
        return {r["benchmark"]: r for r in csv.DictReader(f)}


def style(ax, title: str) -> None:
    ax.set_title(title, fontsize=11, color=TEXT, loc="left")
    ax.set_ylabel("Compression ratio", color=TEXT)
    ax.grid(axis="y", color=GRID, lw=0.8, zorder=0)
    ax.axhline(1.0, color=MUTED, lw=0.8, ls=(0, (3, 3)), zorder=1)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(MUTED)
    ax.tick_params(axis="y", colors=MUTED, length=0)
    ax.tick_params(axis="x", length=0)


def main() -> int:
    wall = [read(d) for d in DUMPS]
    simp = load("pinpoints", {"spec-sjeng.p0"})
    with open(ROOT / "scripts/paper/fig2_compresso.csv") as f:
        order = [r["benchmark"] for r in csv.DictReader(ln for ln in f if not ln.startswith("#"))]
    t1 = wall[1]
    benches = sorted((b for b in t1 if b in simp), key=lambda b: order.index(t1[b]["paper_benchmark"]))
    labels = [t1[b]["paper_benchmark"] for b in benches]
    n = len(benches)

    def w(b: str, key: str) -> float:
        return sum(float(d[b][key]) for d in wall) / len(wall)

    def s(b: str, key: str) -> float:
        return wmean(simp[b], key, weighted=True)

    def p(b: str, key: str) -> float:
        return float(t1[b][key])

    # 1. Per benchmark: wall clock vs SimPoints.
    top = 4.5
    fig, axes = plt.subplots(2, 1, figsize=(0.6 * n + 2, 9), sharey=True)
    for ax, (title, key, _) in zip(axes, PANELS):
        bw = 0.38
        for dx, f, color, name in ((-bw / 2, w, WALL, "Wall-clock dumps (mean of t0, t1, t2)"),
                                   (bw / 2, s, SIMPT, "SimPoint dumps (weighted mean)")):  # fmt: skip
            vals = [f(b, key) for b in benches]
            ax.bar([i + dx for i in range(n)], [min(v, top) for v in vals], bw - 0.04, color=color,
                   label=name, zorder=2)  # fmt: skip
            for i, v in enumerate(vals):
                if v > top:
                    ax.text(i + dx, top + 0.03, f"{v:.1f}", ha="center", va="bottom", fontsize=8, color=TEXT)
        ax.set_xticks(range(n), labels, fontsize=8, color=TEXT, rotation=45, ha="right", rotation_mode="anchor")
        style(ax, title)
    axes[0].set_ylim(0, top + 0.3)
    axes[0].legend(frameon=False, loc="upper right", fontsize=9, ncols=2)
    fig.suptitle(f"Compression ratio per benchmark: wall-clock vs SimPoint snapshots ({n} benchmarks with SimPoint"
                 " dumps, BPC word_bits=64)\nBinned lines before 512 B page rounding; sjeng's 0.35 G setup-phase"
                 " SimPoint left out; dashed line = 1.0, no compression",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out1 = OUT / "fig2_wallclock_vs_simpoints_w64.png"
    fig.savefig(out1, dpi=150)
    plt.close(fig)

    # 2. Averages over the same benchmarks vs the paper.
    series = [("Wall-clock dumps", w, WALL), ("SimPoint dumps", s, SIMPT), ("Paper (Fig. 2)", p, PAPER)]
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    bw = 0.26
    for j, (name, f, color) in enumerate(series):
        xs, vals = [], []
        for i, (_, key, pkey) in enumerate(PANELS):
            vals.append(sum(f(b, pkey if f is p else key) for b in benches) / n)
            xs.append(i + (j - 1) * bw)
        ax.bar(xs, vals, bw - 0.03, color=color, label=name, zorder=2)
        for x, v in zip(xs, vals):
            ax.text(x, v + 0.03, f"{v:.2f}", ha="center", va="bottom", fontsize=9, color=TEXT)
    ax.set_xticks(range(len(PANELS)), ["BPC + LinePack\n(Compresso)", "BPC + LCP-packing\n(prior work)"],
                  fontsize=9, color=TEXT)  # fmt: skip
    style(ax, "")
    ax.set_ylim(0, 2.5)
    ax.legend(frameon=False, loc="upper right", fontsize=9, ncols=3, bbox_to_anchor=(1, 1.02))
    fig.suptitle(f"Average compression ratio over the same {n} benchmarks: our snapshots vs Compresso Fig. 2\n"
                 "Arithmetic mean of per-benchmark line ratios; dashed line = 1.0",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out2 = OUT / "fig2_snapshot_averages_w64.png"
    fig.savefig(out2, dpi=150)
    print(f"wrote {out1}\nwrote {out2}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
