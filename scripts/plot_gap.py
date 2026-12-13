"""Where the Fig. 2 average gap comes from: each benchmark's pull on the average (#7).

Reads RESULTS/validation_wN.csv (from scripts/validate_vs_paper.py) and writes
RESULTS/fig2_gap_per_benchmark_wN.png, a companion to plot_validation.py's chart.

  python scripts/plot_gap.py [N] [RESULTS]     (defaults: 64, results/)

Bar = (ours - paper) / number of benchmarks: how much that benchmark moves the
arithmetic average of Fig. 2. The bars sum to the gap between the two averages.
Benchmarks in Fig. 2 order; the last bars are the total gap, with and without zeusmp.
Needs matplotlib (pip install -e ".[plot]").
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
OURS, PAPER = "#257de0", "#f47230"  # same pair as plot_validation.py
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"


def main() -> int:
    word_bits = sys.argv[1] if len(sys.argv) > 1 else "64"
    res_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "results"
    with open(res_dir / f"validation_w{word_bits}.csv") as f:
        rows = list(csv.DictReader(f))
    with open(ROOT / "scripts/paper/fig2_compresso.csv") as f:
        order = [r["benchmark"] for r in csv.DictReader(ln for ln in f if not ln.startswith("#"))]
    rows.sort(key=lambda r: order.index(r["paper_benchmark"]) if r["paper_benchmark"] in order else 99)
    n = len(rows)
    panels = [("BPC + LinePack (Compresso)", "line_ratio", "paper_bpc_linepack"),
              ("BPC + LCP-packing (prior work)", "lcp_line_ratio", "paper_bpc_lcp")]  # fmt: skip

    labels = [r["paper_benchmark"] for r in rows] + ["Total gap", "Total gap\nwithout zeusmp"]
    x = list(range(n)) + [n + 0.6, n + 1.6]
    fig, axes = plt.subplots(2, 1, figsize=(0.55 * (n + 2) + 2, 9), sharey=True)
    for ax, (title, ours_key, paper_key) in zip(axes, panels):
        diff = [float(r[ours_key]) - float(r[paper_key]) for r in rows]
        contrib = [d / n for d in diff]
        total = sum(contrib)
        nz = [d for r, d in zip(rows, diff) if r["paper_benchmark"] != "zeusmp"]
        paper_nz = [float(r[paper_key]) for r in rows if r["paper_benchmark"] != "zeusmp"]
        total_nz = sum(nz) / len(nz)  # gap between the 29-benchmark averages
        vals = contrib + [total, total_nz]
        colors = [OURS if v > 0 else PAPER for v in contrib] + [MUTED, MUTED]
        ax.bar(x, vals, 0.72, color=colors, zorder=2)
        paper_avg = sum(float(r[paper_key]) for r in rows) / n
        for xi, v, base in ((x[-2], total, paper_avg), (x[-1], total_nz, sum(paper_nz) / len(paper_nz))):
            ax.text(xi, v - 0.004, f"{v:+.3f}\n({v / base * 100:+.1f}%)", ha="center", va="top",
                    fontsize=8, color=TEXT)  # fmt: skip
        for i, (r, v) in enumerate(zip(rows, contrib)):
            if abs(v) >= 0.03:  # label the big movers, zeusmp foremost
                ax.text(i, v + (0.004 if v > 0 else -0.004), f"{v:+.3f}", ha="center",
                        va="bottom" if v > 0 else "top", fontsize=8, color=TEXT)  # fmt: skip
        share = contrib[[r["paper_benchmark"] for r in rows].index("zeusmp")] / total
        ax.set_title(f"{title}: zeusmp is {share * 100:.0f}% of the {total:+.3f} gap", fontsize=11,
                     color=TEXT, loc="left")  # fmt: skip
        ax.axhline(0, color=MUTED, lw=0.8, zorder=3)
        ax.axvline(n - 0.2, color=GRID, lw=1, zorder=1)
        ax.set_xticks(x, labels, fontsize=8, color=TEXT, rotation=45, ha="right", rotation_mode="anchor")
        ax.set_ylabel("Pull on the average ratio", color=TEXT)
        ax.grid(axis="y", color=GRID, lw=0.8, zorder=0)
        for s in ("top", "right", "left", "bottom"):
            ax.spines[s].set_visible(False)
        ax.tick_params(axis="y", colors=MUTED, length=0)
        ax.tick_params(axis="x", length=0)
    lo, hi = axes[0].get_ylim()
    axes[0].set_ylim(lo - 0.03, hi + 0.01)  # room for the labels under the total bars
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (OURS, PAPER, MUTED)]
    axes[0].legend(handles, ["Ours above the paper", "Ours below the paper", "Total gap"],
                   frameon=False, loc="upper right", fontsize=9, ncols=3)  # fmt: skip
    fig.suptitle(f"Where the gap between our Fig. 2 average and the paper's comes from (BPC word_bits={word_bits})\n"
                 f"Bar = (ours - paper) / {n}: how far each benchmark moves the average ratio; "
                 "bars sum to the total gap",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out = res_dir / f"fig2_gap_per_benchmark_w{word_bits}.png"
    fig.savefig(out, dpi=150)
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
