"""Dynamic model per benchmark vs the paper: Fig. 6 final bar and Fig. 7 compression loss (#7).

Reads RESULTS/fig6_ours.csv (from scripts/fig6_vs_paper.py; default results/fig6_uniform3,
traces built from the dumps at 1/6, 1/2 and 5/6 of each run) and the paper's Fig. 6 values
(scripts/paper/fig6_compresso.csv, 8 page sizes). Names map through the Fig. 2 validation CSV.

  python scripts/plot_dynamic.py [RESULTS]

Writes results/summary/img/dynamic_vs_paper.png:
  top     extra accesses per access after every optimisation, no repacking (Fig. 6 final bar),
          ours vs the paper per benchmark, then the averages
  bottom  compression lost vs a fresh compression of the final memory (Fig. 7), without and
          with repacking; the paper gives only the averages (24% and 2.6%, §IV-B4)
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results/summary/img"
OURS, PAPER, REPACK = "#257de0", "#f47230", "#00b894"  # categorical slots 1-3 (validated all-pairs)
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"
PAPER_LOSS = {"no repacking": 24.0, "repacking": 2.6}


def style(ax, title: str, ylabel: str) -> None:
    ax.set_title(title, fontsize=11, color=TEXT, loc="left")
    ax.set_ylabel(ylabel, color=TEXT)
    ax.grid(axis="y", color=GRID, lw=0.8, zorder=0)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(MUTED)
    ax.tick_params(axis="y", colors=MUTED, length=0)
    ax.tick_params(axis="x", length=0)


def main() -> int:
    res = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "results/fig6_uniform3")
    with open(ROOT / "results/fig2_uniform3_t1/validation_w64.csv") as f:
        name = {r["benchmark"]: r["paper_benchmark"] for r in csv.DictReader(f)}
    with open(ROOT / "scripts/paper/fig6_compresso.csv") as f:
        rows = csv.DictReader(ln for ln in f if not ln.startswith("#"))
        paper = {r["benchmark"]: float(r["final"]) for r in rows if r["bar"] == "8 sizes"}
    ours: dict[str, dict[str, dict]] = {}
    with open(res / "fig6_ours.csv") as f:
        for r in csv.DictReader(f):
            if r["bar"] == "Fig. 7":
                ours.setdefault(name[r["benchmark"]], {})[r["step"]] = r
    order = [b for b in paper if b in ours]  # the paper's Fig. 6 order
    missing = set(ours) - set(order)
    assert not missing, f"no paper Fig. 6 value for {missing}"
    n = len(order)
    xs = list(range(n)) + [n + 1]
    labels = order + ["Average"]

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(0.62 * (n + 2) + 2, 10))
    bw = 0.38
    top = 2.0

    # 1. Fig. 6 final bar: extra accesses per access, no repacking.
    for dx, vals, color, lab in (
        (-bw / 2, [float(ours[b]["no repacking"]["total_extra_pct"]) / 100 for b in order], OURS,
         "Ours (dump traces: writebacks only, no reads)"),
        (bw / 2, [paper[b] for b in order], PAPER, "Paper (Fig. 6, final bar, 8 page sizes)"),
    ):  # fmt: skip
        vals = vals + [sum(vals) / n]
        a1.bar(
            [x + dx for x in xs],
            [min(v, top) for v in vals],
            bw - 0.04,
            color=color,
            label=lab,
            zorder=2,
        )
        for x, v in zip(xs, vals):
            if v > top:
                a1.text(
                    x + dx, top + 0.02, f"{v:.1f}", ha="center", va="bottom", fontsize=8, color=TEXT
                )
        a1.text(
            n + 1 + dx,
            vals[-1] + 0.03,
            f"{vals[-1]:.2f}",
            ha="center",
            va="bottom",
            fontsize=7.5,
            color=TEXT,
        )
    a1.set_ylim(0, top + 0.15)
    style(a1, "Extra memory accesses per access after all optimisations, no repacking (Fig. 6 final bar)",
          "Extra accesses per access")  # fmt: skip
    a1.legend(frameon=False, loc="upper right", fontsize=9, ncols=2)

    # 2. Fig. 7: compression lost, without and with repacking. The paper has averages only, so
    # the averages get two groups of their own: ours vs the paper, without and with repacking.
    bw = 0.42
    avg_x = {"no repacking": n + 1, "repacking": n + 2.2}
    for j, (step, color, lab) in enumerate((("no repacking", OURS, "Ours, without repacking"),
                                            ("repacking", REPACK, "Ours, with repacking"))):  # fmt: skip
        vals = [float(ours[b][step]["ratio_loss_pct"]) for b in order]
        dx = (j - 0.5) * bw
        a2.bar([i + dx for i in range(n)], vals, bw - 0.04, color=color, label=lab, zorder=2)
        mean = sum(vals) / n
        x = avg_x[step] - bw / 2
        a2.bar(x, mean, bw - 0.04, color=color, zorder=2)
        a2.text(x, mean + 0.4, f"{mean:.1f}%", ha="center", va="bottom", fontsize=7, color=TEXT)
        x, v = avg_x[step] + bw / 2, PAPER_LOSS[step]
        a2.bar(
            x,
            v,
            bw - 0.04,
            color=PAPER,
            zorder=2,
            label="Paper (§IV-B4, averages only)" if j == 0 else None,
        )
        a2.text(x, v + 0.4, f"{v:g}%", ha="center", va="bottom", fontsize=7, color=TEXT)
    style(
        a2,
        "Compression lost vs a fresh compression of the final memory (Fig. 7)",
        "Compression lost (%)",
    )
    a2.legend(frameon=False, loc="upper left", fontsize=9, ncols=3)
    a2.set_ylim(0, 36)

    tick = {"fontsize": 8, "color": TEXT, "rotation": 45, "ha": "right", "rotation_mode": "anchor"}
    a1.set_xticks(xs, labels, **tick)
    a2.set_xticks(list(range(n)) + list(avg_x.values()),
                  order + ["Average,\nno repacking", "Average,\nrepacking"], **tick)  # fmt: skip
    for ax in (a1, a2):
        ax.axvline(n, color=GRID, lw=1, zorder=0)
    fig.suptitle(f"Dynamic model per benchmark vs Compresso ({n} benchmarks, full Compresso, BPC word_bits=64)\n"
                 "Writeback traces from the dumps at 1/6, 1/2 and 5/6 of each run's instructions; the paper"
                 " publishes Fig. 7 only as averages.\nOur extra accesses are divided by writebacks only (no"
                 " reads in dump traces), so they are an upper bound and not directly comparable",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out = OUT / "dynamic_vs_paper.png"
    fig.savefig(out, dpi=150)
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
