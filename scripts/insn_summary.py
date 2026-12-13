"""Summarise collect_insn_dumps.py results against the paper's Fig. 2 (#7).

Per benchmark: the SimPoint-weighted mean ratio (results/insn/pinpoints) and
the plain mean over K evenly spaced points (results/insn/uniformK), next to
the t1 dump at 1/2 of the run (results/fig2_uniform3_t1/validation_w64.csv) and the paper.
Benchmarks without SimPoints (sphinx3 and the 3 non-SPEC ones) fall back to
their uniform mean (or t1 if there is none) in the "SimPoints" averages, marked with *.

Usage: python scripts/insn_summary.py [--uniform uniform10] [--skip NAME.pK ...] > results/insn/summary.md
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSN = ROOT / "results/insn"


def load(mode: str, skip: set[str] = frozenset()) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for f in sorted((INSN / mode).glob("*.p*.json")):
        if f.stem in skip:
            continue
        r = json.loads(f.read_text())
        out[r["benchmark"]].append(r)
    return out


def wmean(rows: list[dict], key: str, weighted: bool) -> float:
    w = [r["weight"] if weighted else 1.0 for r in rows]
    return sum(r[key] * x for r, x in zip(rows, w)) / sum(w)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uniform", default="uniform10")
    ap.add_argument("--skip", nargs="*", default=["spec-sjeng.p0"],
                    help="dumps to leave out (default: sjeng's setup-phase SimPoint at 0.35 G insn)")
    args = ap.parse_args()
    lines = (ROOT / "scripts/paper/fig2_compresso.csv").read_text().splitlines()
    paper = {r["benchmark"]: r for r in csv.DictReader(x for x in lines if not x.startswith("#"))}
    t1_text = (ROOT / "results/fig2_uniform3_t1/validation_w64.csv").read_text().splitlines()
    t1 = {r["benchmark"]: r for r in csv.DictReader(t1_text)}
    pp, un = load("pinpoints", set(args.skip)), load(args.uniform, set(args.skip))
    names = sorted(set(t1) | set(un), key=lambda n: list(paper).index(t1[n]["paper_benchmark"])
                   if n in t1 and t1[n]["paper_benchmark"] in paper else 99)  # fmt: skip

    rows = []
    for n in names:
        pn = t1[n]["paper_benchmark"] if n in t1 else n
        row = {"name": pn, "paper": float(paper[pn]["bpc_linepack"]), "paper_lcp": float(paper[pn]["bpc_lcp"]),
               "t1": float(t1[n]["line_ratio"]), "t1_lcp": float(t1[n]["lcp_line_ratio"])}  # fmt: skip
        if un.get(n):
            row["uni"] = wmean(un[n], "line_ratio", False)
            row["uni_lcp"] = wmean(un[n], "lcp_line_ratio", False)
            row["uni_min"] = min(r["line_ratio"] for r in un[n])
            row["uni_max"] = max(r["line_ratio"] for r in un[n])
            row["uni_zero"] = wmean(un[n], "zero_page_pct", False)
        if pp.get(n):
            row["sp"] = wmean(pp[n], "line_ratio", True)
            row["sp_lcp"] = wmean(pp[n], "lcp_line_ratio", True)
            row["sp_zero"] = wmean(pp[n], "zero_page_pct", True)
            row["sp_n"] = len(pp[n])
        rows.append(row)

    f = lambda x: f"{x:.2f}" if isinstance(x, float) else "-"
    print("| Benchmark | Paper | t1 (1/2 of the run) | SimPoints (weighted) | Uniform mean | Uniform min–max | "
          "Zero pages: SimPoints / uniform |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for r in rows:
        sp = f"{r['sp']:.2f} ({r['sp_n']})" if "sp" in r else "-"
        z = (f"{r['sp_zero']:.0f}%" if "sp" in r else "-") + " / " + (f"{r['uni_zero']:.0f}%" if "uni" in r else "-")
        print(f"| {r['name']} | {r['paper']:.2f} | {r['t1']:.2f} | {sp} | {f(r.get('uni'))} | "
              f"{f(r.get('uni_min'))}–{f(r.get('uni_max'))} | {z} |")  # fmt: skip

    def avg(key: str, fallbacks: tuple[str, ...], sel) -> tuple[float, int, int]:
        xs, fb = [], 0
        for r in rows:
            if not sel(r):
                continue
            k = next((k for k in (key, *fallbacks) if k in r), None)
            if k is not None:
                xs.append(r[k])
                fb += k != key
        return sum(xs) / len(xs) if xs else float("nan"), len(xs), fb

    print("\n| Average (line ratio) | Benchmarks | Paper | t1 | SimPoints* | Uniform mean |")
    print("| --- | --- | --- | --- | --- | --- |")
    for label, sel in [("all", lambda r: True), ("without zeusmp", lambda r: r["name"] != "zeusmp")]:
        for scheme, suf in [("BPC + LinePack", ""), ("BPC + LCP", "_lcp")]:
            p = avg("paper" + suf, (), sel)
            t = avg("t1" + suf, (), sel)
            s = avg("sp" + suf, ("uni" + suf, "t1" + suf), sel)
            u = avg("uni" + suf, (), sel)
            print(f"| {scheme}, {label} | {p[1]} | {p[0]:.2f} | {t[0]:.2f} | "
                  f"{s[0]:.2f} ({s[2]} without SimPoints use uniform, else t1) | {u[0]:.2f} ({u[1]}) |")
    # SimPoint-only subset, so the comparison isn't mixed
    sub = [r for r in rows if "sp" in r]
    if sub:
        m = lambda k: sum(r[k] for r in sub) / len(sub)
        print(f"\nOnly the {len(sub)} benchmarks with SimPoints: paper {m('paper'):.2f}, t1 {m('t1'):.2f}, "
              f"SimPoints {m('sp'):.2f}" + (f", uniform {m('uni'):.2f}" if all('uni' in r for r in sub) else ""))
        mad = lambda k: sum(abs(r[k] - r["paper"]) for r in sub) / len(sub)
        print(f"Mean |ours − paper| on that subset: t1 {mad('t1'):.2f}, SimPoints {mad('sp'):.2f}"
              + (f", uniform {mad('uni'):.2f}" if all('uni' in r for r in sub) else ""))


if __name__ == "__main__":
    main()
