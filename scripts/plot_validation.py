"""Fig. 2-style chart: our compression ratio per benchmark next to the paper's (#7).

Reads RESULTS/validation_wN.csv (from scripts/validate_vs_paper.py) and writes
RESULTS/fig2_ours_vs_paper_wN.png.

  python scripts/plot_validation.py [N] [RESULTS]     (defaults: 64, results/)

Two rows, BPC + LinePack and BPC + LCP-packing. Each benchmark gets our bar
(binned lines, before 512 B page rounding, which is what Fig. 2 plots) next to
the paper's bar. Benchmarks are in Fig. 2 order; open stand-ins for SPEC
programs are marked "≈". Needs matplotlib (pip install -e ".[plot]").
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
OURS, PAPER = "#257de0", "#f47230"  # categorical slots 1-2 (validated light-mode pair)
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"
EXACT = {"graph500", "forestfire", "pagerank"}  # same program as the paper (plus every spec-*)


def main() -> int:
    word_bits = sys.argv[1] if len(sys.argv) > 1 else "64"
    res_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "results"
    with open(res_dir / f"validation_w{word_bits}.csv") as f:
        rows = list(csv.DictReader(f))
    with open(ROOT / "scripts/paper/fig2_compresso.csv") as f:
        order = [r["benchmark"] for r in csv.DictReader(ln for ln in f if not ln.startswith("#"))]
    rows.sort(key=lambda r: order.index(r["paper_benchmark"]) if r["paper_benchmark"] in order else 99)

    def label(r: dict) -> str:
        exact = r["benchmark"] in EXACT or r["benchmark"].startswith("spec-")
        return r["paper_benchmark"] if exact else f"{r['benchmark']}\n(≈ {r['paper_benchmark']})"

    labels = [label(r) for r in rows] + [f"Average\n({len(rows)})"]
    panels = [("BPC + LinePack (Compresso)", "line_ratio", "bpc_linepack"),
              ("BPC + LCP-packing (prior work)", "lcp_line_ratio", "bpc_lcp")]  # fmt: skip

    n = len(labels)
    fig, axes = plt.subplots(2, 1, figsize=(max(9, 0.62 * n + 2), 9), sharey=True)
    ymax = 0.0
    for ax, (title, ours_key, paper_key) in zip(axes, panels):
        ours = [float(r[ours_key]) for r in rows]
        paper = [float(r["paper_" + paper_key]) for r in rows]
        ours.append(sum(ours) / len(ours))
        paper.append(sum(paper) / len(paper))  # paper's bars for the same benchmarks
        ymax = max(ymax, *ours, *paper)
        w = 0.4
        for dx, vals, color, name in ((-w / 2, ours, OURS, "Ours"), (w / 2, paper, PAPER, "Paper (Fig. 2)")):
            ax.bar([i + dx for i in range(n)], vals, w - 0.04, color=color, label=name, zorder=2)
        for i in (n - 1,):  # label only the averages; per-bar values are in validation_wN.md
            for dx, v in ((-w / 2, ours[i]), (w / 2, paper[i])):
                ax.text(i + dx, v + 0.05, f"{v:.2f}", ha="center", va="bottom", fontsize=8, color=TEXT)
        ax.axvline(n - 1.5, color=GRID, lw=1, zorder=1)
        ax.axhline(1.0, color=MUTED, lw=0.8, ls=(0, (3, 3)), zorder=1)
        ax.set_xticks(range(n), labels, fontsize=8, color=TEXT, rotation=45, ha="right",
                      rotation_mode="anchor")  # fmt: skip
        ax.set_title(title, fontsize=11, color=TEXT, loc="left")
        ax.set_ylabel("Compression ratio", color=TEXT)
        ax.grid(axis="y", color=GRID, lw=0.8, zorder=0)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(MUTED)
        ax.tick_params(axis="y", colors=MUTED, length=0)
        ax.tick_params(axis="x", length=0)
    top = min(ymax * 1.1, 4.5)  # zeusmp reaches 7.2 in the paper; Fig. 2 also clips at 4
    axes[0].set_ylim(0, top)
    for ax, (_, ours_key, paper_key) in zip(axes, panels):
        for i, r in enumerate(rows):  # mark clipped bars with their value, as Fig. 2 does
            for dx, v in ((-0.2, float(r[ours_key])), (0.2, float(r["paper_" + paper_key]))):
                if v > top:
                    ax.text(i + dx, top, f"{v:.1f}", ha="center", va="bottom", fontsize=8, color=TEXT)
    axes[0].legend(frameon=False, loc="upper right", fontsize=9, ncols=2)
    fig.suptitle(f"Compression ratio per benchmark, ours vs Compresso Fig. 2 (BPC word_bits={word_bits})\n"
                 "Binned lines before 512 B page rounding; dashed line = 1.0, no compression; ≈ = open stand-in",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out = res_dir / f"fig2_ours_vs_paper_w{word_bits}.png"
    fig.savefig(out, dpi=150)
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
