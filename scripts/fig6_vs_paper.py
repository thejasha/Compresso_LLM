"""Fig. 6 / Fig. 7 of Compresso on our traces, against the paper (#6, #7).

For each trace directory (default data/traces/*, from scripts/bench/build_dump_traces.py)
runs dynamic.fig6: the paper's steps on two bars (8 fixed-chunk page sizes,
4 variable sizes) plus the Fig. 7 repacking pair, in one replay per trace.

Values are extra accesses (data movement + metadata-cache misses) per access of
an uncompressed system. Dump-diff traces have no reads, so the denominator is
writebacks only: our fractions are an upper bound next to the paper's
(whose denominator counts reads too). Compare the shape of the steps, not the height.

By default only the full system runs (with and without repacking) and is compared
with the paper's final numbers; --steps adds every Fig. 6 step (13 models, slow).

Usage: python scripts/fig6_vs_paper.py [--steps] [--traces GLOB ...] [--out DIR] [--jobs N]
Writes OUT/fig6_ours.csv and OUT/fig6_vs_paper.md (default results/fig6, gitignored).
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from compresso import bpc, dynamic

STEPS = {
    "8 sizes": ["baseline", "+aligned_bins", "+predictor", "+expansion", "+md_cache_opt"],
    "4 sizes": ["baseline", "+aligned_bins", "+predictor", "+md_cache_opt"],
}
PAPER_COL = {"baseline": "baseline", "+aligned_bins": "after_aligned_bins",
             "+predictor": "after_predictor", "+expansion": "after_expansion",
             "+md_cache_opt": "final"}  # fmt: skip


def run_one(
    trace_dir: str, steps: bool = False, which: int | None = None, word_bits: int = 64
) -> tuple[str, list[dict]]:
    """Full Compresso with and without repacking; with `steps`, every Fig. 6 step too.

    `which` (0 or 1) runs only one of the Fig. 7 pair, so the two can use two cores.
    """
    cfg = replace(bpc.COMPRESSO, word_bits=word_bits)
    if steps:
        return Path(trace_dir).name, dynamic.fig6(trace_dir, bpc_cfg=cfg)
    pair = [(bar, step, c) for bar, step, c in dynamic.fig6_steps() if bar == "Fig. 7"]
    if which is not None:
        pair = [pair[which]]
    stats = dynamic.replay_many(trace_dir, [c for _, _, c in pair], bpc_cfg=cfg)
    return Path(trace_dir).name, [
        {"bar": bar, "step": step, **s.as_row()} for (bar, step, _), s in zip(pair, stats)
    ]


def load_paper() -> tuple[dict, dict[str, str]]:
    with open(ROOT / "scripts/paper/fig6_compresso.csv") as f:
        rows = csv.DictReader(line for line in f if not line.startswith("#"))
        paper = {(r["benchmark"], r["bar"]): r for r in rows}
    names = {}
    for cfg in ("benchmarks.json", "spec2006.json"):
        p = ROOT / "scripts/bench" / cfg
        if p.is_file():
            names |= {b["name"]: b.get("paper", "") for b in json.loads(p.read_text())["benchmarks"]}
    return paper, names


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def final_section(results: dict[str, list[dict]], paper: dict, matched: dict) -> list[str]:
    """Full Compresso vs the paper's final numbers, one row per benchmark."""
    lines = ["## Full Compresso vs the paper's final results", "",
             ("Every optimisation on (8 page sizes, 0/8/32/64 bins, inflation room, predictor, "
             "expansion, metadata half-entries, repacking). Extra = data movement + metadata "
             "misses per access; 'no repack' is the paper's final Fig. 6 bar, 'full' adds "
             "repacking's cost."), "",
             ("| benchmark | ratio start | ratio end | capacity | extra (no repack) | paper Fig. 6 final "
             "| extra (full) | loss no repack | loss full |"),
             "|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    cols = {k: [] for k in ("start", "end", "x0", "px", "x1", "l0", "l1")}
    for b in sorted(results):
        r = {x["step"]: x for x in results[b] if x["bar"] == "Fig. 7"}
        off, on = r["no repacking"], r["repacking"]
        x0 = off["total_extra"] / max(off["accesses"], 1)
        x1 = on["total_extra"] / max(on["accesses"], 1)
        pn = matched.get(b)
        px = float(paper[(pn, "8 sizes")]["final"]) if pn else None
        vals = {"start": on["ratio_start"], "end": on["ratio_end"], "x0": x0, "x1": x1,
                    "l0": off["ratio_loss_pct"], "l1": on["ratio_loss_pct"]}  # fmt: skip
        for k, v in vals.items():
            if v != float("inf"):
                cols[k].append(v)
        if px is not None:
            cols["px"].append(px)
        lines.append(f"| {b}{' → ' + pn if pn else ''} | {on['ratio_start']:.2f} | {on['ratio_end']:.2f} "
                     f"| {100 * (on['ratio_end'] - 1):+.0f}% | {x0:.3f} | {'' if px is None else f'{px:.3f}'} "
                     f"| {x1:.3f} | {off['ratio_loss_pct']:.1f}% | {on['ratio_loss_pct']:.1f}% |")  # fmt: skip
    m = {k: mean(v) for k, v in cols.items()}
    pa = float(paper[("Average", "8 sizes")]["final"])
    lines += [
        (f"| **ours, mean** | {m['start']:.2f} | {m['end']:.2f} | {100 * (m['end'] - 1):+.0f}% "
        f"| **{m['x0']:.3f}** | {m['px']:.3f} (same benchmarks) | {m['x1']:.3f} "
        f"| **{m['l0']:.1f}%** | **{m['l1']:.1f}%** |"),
        f"| **paper** | | 1.85 (§IV-A1) | **+85%** | **{pa:.3f}** (Average bar) | | | **24%** | **2.6%** |",
        "", "Means are arithmetic over benchmarks (infinite ratios of all-zero memory left out).", "",
    ]  # fmt: skip
    return lines


def report(results: dict[str, list[dict]], out: Path) -> str:
    paper, names = load_paper()
    lines = ["# Fig. 6 / Fig. 7: ours vs the paper (BPC 64-bit words unless the CSV says otherwise)", "",
             ("Extra accesses per access of an uncompressed system after each step "
             "(data movement + metadata-cache misses). Traces without reads.bin (dump diffs, "
             "current gem5 captures) divide by writebacks only: an upper bound. Paper: Fig. 6, read "
             "from the PDF (scripts/paper/fig6_compresso.csv)."), ""]  # fmt: skip
    matched = {b: names.get(b, "") for b in results if (names.get(b, ""), "8 sizes") in paper}
    lines += final_section(results, paper, matched)
    has_steps = any(r["bar"] == "8 sizes" for rows in results.values() for r in rows)

    for bar, steps in STEPS.items() if has_steps else ():
        lines += [f"## Fig. 6, {bar}", "", "| benchmark | " + " | ".join(steps) + " |",
                  "|---|" + "---|" * len(steps)]  # fmt: skip
        ours_avg = {s: [] for s in steps}
        paper_avg = {s: [] for s in steps}
        for b in sorted(results):
            by_step = {r["step"]: r for r in results[b] if r["bar"] == bar}
            pn = matched.get(b)
            cells = []
            for s in steps:
                v = by_step[s]["total_extra"] / max(by_step[s]["accesses"], 1)
                ours_avg[s].append(v)
                cell = f"{v:.2f}"
                if pn:
                    p = float(paper[(pn, bar)][PAPER_COL[s]])
                    paper_avg[s].append(p)
                    cell += f" ({p:.2f})"
                cells.append(cell)
            lines.append(f"| {b}{' → ' + pn if pn else ''} | " + " | ".join(cells) + " |")
        pa = paper[("Average", bar)]
        lines += [
            "| **ours, mean** | " + " | ".join(f"**{mean(ours_avg[s]):.2f}**" for s in steps) + " |",
            "| paper, same benchmarks | " + " | ".join(f"{mean(paper_avg[s]):.2f}" for s in steps) + " |",
            "| paper, Average bar | " + " | ".join(f"{float(pa[PAPER_COL[s]]):.2f}" for s in steps) + " |",
            "", "Cells: ours (paper).", "",
        ]  # fmt: skip

    lines += ["## Fig. 7: compression lost without repacking", "",
              "| benchmark | ideal ratio | no repacking | loss | repacking | loss | repack accesses / access |",
              "|---|---|---|---|---|---|---|"]  # fmt: skip
    loss_off, loss_on = [], []
    for b in sorted(results):
        r7 = {r["step"]: r for r in results[b] if r["bar"] == "Fig. 7"}
        off, on = r7["no repacking"], r7["repacking"]
        loss_off.append(off["ratio_loss_pct"])
        loss_on.append(on["ratio_loss_pct"])
        cost = (on["total_extra"] - off["total_extra"]) / max(on["accesses"], 1)
        lines.append(f"| {b} | {off['ratio_ideal']:.2f} | {off['ratio_end']:.2f} | "
                     f"{off['ratio_loss_pct']:.1f}% | {on['ratio_end']:.2f} | "
                     f"{on['ratio_loss_pct']:.1f}% | {cost:+.3f} |")  # fmt: skip
    lines += [f"| **mean** | | | **{mean(loss_off):.1f}%** | | **{mean(loss_on):.1f}%** | |",
              "| paper (§IV-B4, Fig. 7) | | | 24% | | 2.6% | |", ""]  # fmt: skip

    pred = [r for b in results for r in results[b] if r["step"] == "no repacking"]
    tp, fp, fn = (sum(r[k] for r in pred) for k in ("predictor_tp", "predictor_fp", "predictor_fn"))
    lines += ["## Page-overflow predictor (8 sizes, final config)", "",
              f"TP {tp}, FP {fp}, FN {fn}. Paper: false negatives 22.5%, false positives 19%.", ""]  # fmt: skip
    text = "\n".join(lines)
    (out / "fig6_vs_paper.md").write_text(text)
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--traces", nargs="+", default=[str(ROOT / "data/traces/*")])
    ap.add_argument("--out", default=str(ROOT / "results/fig6"))
    ap.add_argument("--word-bits", type=int, default=64,
                    help="BPC word size (64 matches the static validation)")  # fmt: skip
    ap.add_argument("--steps", action="store_true", help="also every Fig. 6 step on both bars (slow)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = ap.parse_args(argv)
    dirs = sorted({d for g in args.traces for d in glob.glob(g) if Path(d, "writebacks.bin").is_file()})
    if not dirs:
        print("fig6_vs_paper: no trace directories found", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # One JSON per trace, written as soon as it's done: a rerun skips finished traces.
    cache = out / f"per_trace{'_steps' if args.steps else ''}_w{args.word_bits}"
    cache.mkdir(exist_ok=True)
    results = {}
    todo = []
    for d in dirs:
        f = cache / f"{Path(d).name}.json"
        if f.is_file():
            results[Path(d).name] = json.loads(f.read_text())
        else:
            todo.append(d)
    todo.sort(key=lambda d: Path(d, "writebacks.bin").stat().st_size, reverse=True)  # longest first
    # Without --steps, each trace's two configs run as two tasks (twice the parallelism).
    parts = [None] if args.steps else [0, 1]
    partial: dict[str, list] = {}
    with ProcessPoolExecutor(args.jobs) as ex:
        futs = [ex.submit(run_one, d, args.steps, w, args.word_bits) for d in todo for w in parts]
        for fut in as_completed(futs):
            name, rows = fut.result()
            partial.setdefault(name, []).extend(rows)
            if len(partial[name]) < len(parts) * len(rows):
                continue
            order = {"no repacking": 0, "repacking": 1}
            rows = sorted(partial.pop(name), key=lambda r: order.get(r["step"], 0))
            (cache / f"{name}.json").write_text(json.dumps(rows))
            results[name] = rows
            print(f"done {name} ({len(results)}/{len(dirs)})", file=sys.stderr, flush=True)
    with open(out / "fig6_ours.csv", "w", newline="") as f:
        w = None
        for name, rows in sorted(results.items()):
            for r in rows:
                if w is None:
                    w = csv.DictWriter(f, fieldnames=["benchmark", *r])
                    w.writeheader()
                w.writerow({"benchmark": name, **r})
    print(report(results, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
