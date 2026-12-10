"""List SPEC PinPoints whose atomic FF+capture is estimated under BUDGET_MIN minutes."""

from __future__ import annotations

import json
from pathlib import Path

RATE = 1.25e6  # measured atomic inst/s (mcf smoke)
BUDGET_MIN = 15
MAX_TOTAL = RATE * BUDGET_MIN * 60

SPEC_ROOT = Path(__file__).resolve().parents[2] / "spec2006"
if not SPEC_ROOT.exists():
    SPEC_ROOT = Path(__file__).resolve().parents[1].parent / "spec2006"

FILES = [
    "spec_pin_points.txt",
    "spec_pin_points_7M.txt",
    "spec_pin_points_10M.txt",
    "spec_pin_points_100M.txt",
]


def parse_files() -> list[dict]:
    rows = []
    for fn in FILES:
        p = SPEC_ROOT / fn
        if not p.exists():
            continue
        cur = None
        for line in p.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            if "/" in line and ".pp" in line:
                cur = (line.split("/")[0], line.split("/")[-1], fn)
                continue
            if line.startswith("Weight"):
                continue
            parts = line.split()
            if cur and len(parts) == 3:
                try:
                    w, ic, length = int(parts[0]), int(parts[1]), int(parts[2])
                except ValueError:
                    continue
                rows.append(
                    {
                        "bench": cur[0],
                        "start": ic,
                        "length": length,
                        "weight": w,
                        "variant": cur[1],
                        "file": fn,
                    }
                )
    return rows


def unique_short(rows: list[dict]) -> list[dict]:
    best: dict[tuple, dict] = {}
    for r in rows:
        key = (r["bench"].lower(), r["start"], r["length"])
        if key not in best or r["weight"] > best[key]["weight"]:
            best[key] = r
    out = []
    for r in best.values():
        total = r["start"] + r["length"]
        est_s = total / RATE
        if est_s <= BUDGET_MIN * 60:
            r = dict(r)
            r["est_seconds"] = est_s
            r["est_minutes"] = est_s / 60
            out.append(r)
    out.sort(key=lambda x: (x["est_seconds"], x["bench"].lower(), -x["length"]))
    return out


def cmd_args(bench: str) -> str:
    d = SPEC_ROOT / bench
    if not d.exists():
        # case
        matches = [p for p in SPEC_ROOT.iterdir() if p.name.lower() == bench.lower()]
        d = matches[0] if matches else d
    scripts = list(d.glob("*.do.it.sh")) if d.exists() else []
    if not scripts:
        return ""
    text = scripts[0].read_text(errors="replace")
    # $PIN_PREFIX ./binary args...
    for line in text.splitlines():
        line = line.strip()
        if "./" in line and not line.startswith("#"):
            # drop prefix and binary
            rest = line.split("./", 1)[-1]
            parts = rest.split()
            # binary then args; drop redirects
            args = []
            for p in parts[1:]:
                if p.startswith(">"):
                    break
                args.append(p)
            return " ".join(args)
    return ""


def binary_path(bench: str) -> Path | None:
    matches = [p for p in SPEC_ROOT.iterdir() if p.is_dir() and p.name.lower() == bench.lower()]
    if not matches:
        return None
    d = matches[0]
    for name in (
        f"{d.name}_base.x86_64_sse",
        f"{bench}_base.x86_64_sse",
    ):
        p = d / name
        if p.exists():
            return p
    found = list(d.glob("*_base.x86_64_sse"))
    return found[0] if found else None


def main() -> None:
    rows = unique_short(parse_files())
    jobs = []
    print(
        f"Atomic rate {RATE:.2e} inst/s, budget {BUDGET_MIN} min "
        f"=> start+length <= {MAX_TOTAL:.3e}"
    )
    print(f"{len(rows)} unique short PinPoints\n")
    print(f"{'min':>6} {'bench':12} {'start':>16} {'len':>12} {'w':>4} file")
    for r in rows:
        bpath = binary_path(r["bench"])
        args = cmd_args(r["bench"])
        jobs.append(
            {
                **r,
                "binary": str(bpath) if bpath else None,
                "workdir": str(bpath.parent) if bpath else None,
                "cmd_args": args,
                "trace_name": (
                    f"{r['bench']}_ff{r['start']}_n{r['length']}"
                ),
            }
        )
        print(
            f"{r['est_minutes']:6.2f} {r['bench']:12} {r['start']:16,} "
            f"{r['length']:12,} {r['weight']:4} {r['file']}"
        )
    missing = [j for j in jobs if not j["binary"]]
    print(f"\nmissing binaries: {[j['bench'] for j in missing]}")
    out = Path(__file__).with_name("short_pinpoints.json")
    out.write_text(json.dumps(jobs, indent=2) + "\n")
    print(f"wrote {out} ({len(jobs)} jobs)")


if __name__ == "__main__":
    main()
