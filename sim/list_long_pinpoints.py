"""PinPoints estimated OVER 15 minutes — for CAE overnight parallel runs."""

from pathlib import Path

from list_short_pinpoints import RATE, BUDGET_MIN, SPEC_ROOT, parse_files, binary_path, cmd_args
import json

rows = parse_files()
best = {}
for r in rows:
    key = (r["bench"].lower(), r["start"], r["length"])
    if key not in best or r["weight"] > best[key]["weight"]:
        best[key] = r
long = []
for r in best.values():
    total = r["start"] + r["length"]
    est = total / RATE
    if est > BUDGET_MIN * 60:
        r = dict(r)
        r["est_minutes"] = est / 60
        r["est_hours"] = est / 3600
        bp = binary_path(r["bench"])
        r["binary"] = str(bp) if bp else None
        r["workdir"] = str(bp.parent) if bp else None
        r["cmd_args"] = cmd_args(r["bench"])
        r["trace_name"] = f"{r['bench']}_ff{r['start']}_n{r['length']}"
        long.append(r)
long.sort(key=lambda x: x["est_minutes"])
out = Path(__file__).with_name("long_pinpoints.json")
out.write_text(json.dumps(long, indent=2) + "\n")
print(f"{len(long)} long unique PinPoints (> {BUDGET_MIN} min @ {RATE:.2e} inst/s)")
print("shortest 8:")
for r in long[:8]:
    print(
        f"  {r['est_hours']:6.1f}h  {r['bench']:12} start={r['start']:,} "
        f"len={r['length']:,}"
    )
print(f"wrote {out}")
