"""Snapshot timing: three-point dumps vs SimPoint dumps, then their averages vs Fig. 2 (#7).

t0 / t1 / t2 are the dumps at 1/6, 1/2 and 5/6 of each run's retired instructions
(results/insn/uniform3, from scripts/collect_insn_dumps.py --points uniform:3). The SimPoint
dumps are results/insn/pinpoints, weighted as in scripts/insn_summary.py, sjeng's setup-phase
p0 left out. Paper values come from results/fig2_uniform3_t1/validation_w64.csv.

  python scripts/plot_snapshots.py

Writes to results/summary/img/:
  fig2_threepoint_vs_simpoints_w64.png  per benchmark (those with SimPoints): mean of t0, t1, t2
                                        next to the SimPoint-weighted mean
  fig2_snapshot_averages_w64.png        the averages of those two next to the paper's average
                                        over the same benchmarks
  fig2_no_simpoints_vs_paper_w64.png    the benchmarks without SimPoints: t0-t2 mean vs the paper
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
from insn_summary import load, wmean

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results/summary/img"
WALL, PAPER, SIMPT = "#257de0", "#f47230", "#00b894"  # categorical slots 1-3 (validated all-pairs)
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"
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
    three = load("uniform3")
    t1 = read("fig2_uniform3_t1")  # paper values and names
    simp = load("pinpoints", {"spec-sjeng.p0"})
    with open(ROOT / "scripts/paper/fig2_compresso.csv") as f:
        order = [r["benchmark"] for r in csv.DictReader(ln for ln in f if not ln.startswith("#"))]
    benches = sorted(
        (b for b in t1 if b in simp), key=lambda b: order.index(t1[b]["paper_benchmark"])
    )
    n = len(benches)

    def gi(v: float) -> str:  # instructions in billions
        g = v / 1e9
        return f"{g:.0f}" if g >= 10 else f"{g:.1f}".rstrip("0").rstrip(".")

    def times(b: str) -> str:  # t0-t2 positions, then the SimPoint positions (range), in G insn
        run = 2 * sorted(r["insn"] for r in three[b])[1]  # t1 is the midpoint
        st = sorted(r["insn"] for r in simp[b])
        sp = gi(st[0]) if len(st) == 1 else f"{gi(st[0])}–{gi(st[-1])}"
        return f"run {gi(run)} G\nSP {sp}"

    labels = [f"{t1[b]['paper_benchmark']}\n{times(b)}" for b in benches]

    def w(b: str, key: str) -> float:
        return wmean(three[b], key, weighted=False)

    def s(b: str, key: str) -> float:
        return wmean(simp[b], key, weighted=True)

    def p(b: str, key: str) -> float:
        return float(t1[b][key])

    # 1. Per benchmark: three fixed points vs SimPoints.
    top = 4.5
    fig, axes = plt.subplots(2, 1, figsize=(0.85 * n + 2, 10), sharey=True)
    for ax, (title, key, _) in zip(axes, PANELS):
        bw = 0.38
        for dx, f, color, name in ((-bw / 2, w, WALL, "t0, t1, t2 at 1/6, 1/2, 5/6 of the run (mean)"),
                                   (bw / 2, s, SIMPT, "SimPoint dumps (weighted mean)")):  # fmt: skip
            vals = [f(b, key) for b in benches]
            ax.bar([i + dx for i in range(n)], [min(v, top) for v in vals], bw - 0.04, color=color,
                   label=name, zorder=2)  # fmt: skip
            for i, v in enumerate(vals):
                if v > top:
                    ax.text(
                        i + dx,
                        top + 0.03,
                        f"{v:.1f}",
                        ha="center",
                        va="bottom",
                        fontsize=8,
                        color=TEXT,
                    )
        ax.set_xticks(range(n), labels, fontsize=7, color=TEXT)
        style(ax, title)
    axes[0].set_ylim(0, top + 0.3)
    axes[0].legend(frameon=False, loc="upper right", fontsize=9, ncols=2)
    fig.suptitle(f"Compression ratio per benchmark: three fixed points vs SimPoint snapshots ({n} benchmarks with SimPoint"
                 " dumps, BPC word_bits=64)\nBinned lines before 512 B page rounding; sjeng's 0.35 G setup-phase"
                 " SimPoint left out; dashed line = 1.0, no compression\nUnder each name: length of the run, then the range of the SimPoint dumps (SP), in billions of"
                 " retired instructions; t0, t1, t2 sit at 1/6, 1/2, 5/6 of the run",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out1 = OUT / "fig2_threepoint_vs_simpoints_w64.png"
    fig.savefig(out1, dpi=150)
    plt.close(fig)

    # 2. Averages over the same benchmarks vs the paper.
    series = [
        ("t0, t1, t2 (1/6, 1/2, 5/6)", w, WALL),
        ("SimPoint dumps", s, SIMPT),
        ("Paper (Fig. 2)", p, PAPER),
    ]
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
    plt.close(fig)

    # 3. The benchmarks without SimPoints: three fixed points vs the paper.
    rest = sorted(
        (b for b in t1 if b not in simp), key=lambda b: order.index(t1[b]["paper_benchmark"])
    )
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.6), sharey=True)
    bw = 0.36
    for ax, (title, key, pkey) in zip(axes, PANELS):
        for dx, f, k, color, name in ((-bw / 2, w, key, WALL, "t0, t1, t2 at 1/6, 1/2, 5/6 (mean)"),
                                      (bw / 2, p, pkey, PAPER, "Paper (Fig. 2)")):  # fmt: skip
            vals = [f(b, k) for b in rest]
            xs = [i + dx for i in range(len(rest))]
            ax.bar(xs, vals, bw - 0.04, color=color, label=name, zorder=2)
            for x, v in zip(xs, vals):
                ax.text(x, v + 0.03, f"{v:.2f}", ha="center", va="bottom", fontsize=8, color=TEXT)
        ax.set_xticks(
            range(len(rest)), [t1[b]["paper_benchmark"] for b in rest], fontsize=9, color=TEXT
        )
        style(ax, title)
        ax.set_ylabel("Compression ratio" if ax is axes[0] else "", color=TEXT)
    axes[0].set_ylim(0, 2.9)
    axes[0].legend(frameon=False, loc="upper left", fontsize=8)
    fig.suptitle(f"The {len(rest)} benchmarks with no SimPoints: three fixed points vs Compresso Fig. 2\n"
                 "Binned lines before 512 B page rounding; dashed line = 1.0, no compression",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out3 = OUT / "fig2_no_simpoints_vs_paper_w64.png"
    fig.savefig(out3, dpi=150)
    plt.close(fig)

    # 4. All benchmarks: mean of t0, t1, t2 vs the paper, plus the averages.
    allb = sorted(three, key=lambda b: order.index(t1[b]["paper_benchmark"]))
    m = len(allb)
    top = 4.5
    fig, axes = plt.subplots(2, 1, figsize=(0.62 * (m + 2) + 2, 10), sharey=True)
    bw = 0.38
    for ax, (title, key, pkey) in zip(axes, PANELS):
        for dx, f, k, color, name in ((-bw / 2, w, key, WALL, "Ours: mean of t0, t1, t2 (1/6, 1/2, 5/6 of the run)"),
                                      (bw / 2, p, pkey, PAPER, "Paper (Fig. 2)")):  # fmt: skip
            vals = [f(b, k) for b in allb]
            vals.append(sum(vals) / m)  # the average, after a gap
            xs = [i + dx for i in range(m)] + [m + 1 + dx]
            ax.bar(xs, [min(v, top) for v in vals], bw - 0.04, color=color, label=name, zorder=2)
            for x, v in zip(xs, vals):
                if v > top:
                    ax.text(
                        x, top + 0.03, f"{v:.1f}", ha="center", va="bottom", fontsize=8, color=TEXT
                    )
            ax.text(xs[-1], vals[-1] + 0.05, f"{vals[-1]:.2f}", ha="center", va="bottom",
                    fontsize=7.5, color=TEXT)  # fmt: skip
        ax.axvline(m, color=GRID, lw=1, zorder=0)
        ax.set_xticks(list(range(m)) + [m + 1], [t1[b]["paper_benchmark"] for b in allb] + ["Average"],
                      fontsize=8, color=TEXT, rotation=45, ha="right", rotation_mode="anchor")  # fmt: skip
        style(ax, title)
    axes[0].set_ylim(0, top + 0.3)
    axes[0].legend(frameon=False, loc="upper right", fontsize=9, ncols=2)
    fig.suptitle(f"Compression ratio per benchmark: our three fixed snapshots vs Compresso Fig. 2 ({m} benchmarks,"
                 " BPC word_bits=64)\nOurs = mean of the dumps at 1/6, 1/2 and 5/6 of each run's retired"
                 " instructions; binned lines before 512 B page rounding;\nbars above 4.5 are cut, value on top;"
                 " dashed line = 1.0, no compression",
                 fontsize=10, color=MUTED, x=0.01, ha="left")  # fmt: skip
    fig.tight_layout()
    out4 = OUT / "fig2_threepoint_vs_paper_w64.png"
    fig.savefig(out4, dpi=150)
    print(f"wrote {out1}\nwrote {out2}\nwrote {out3}\nwrote {out4}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
