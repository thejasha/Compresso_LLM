#!/usr/bin/env bash
# Run every PinPoint whose atomic FF+capture is estimated < 15 minutes.
# Jobs: sim/short_pinpoints.json (from sim/list_short_pinpoints.py)
#
#   SKIP_REBUILD=1 bash sim/run-short-pinpoints.sh
set -euo pipefail

SIM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SIM_DIR/.." && pwd)"
JOBS="${JOBS:-$SIM_DIR/short_pinpoints.json}"
LOG="${LOG:-$REPO_DIR/data/traces/short_pinpoints_batch.log}"
SKIP_REBUILD="${SKIP_REBUILD:-1}"
export SKIP_REBUILD

if [[ ! -f "$JOBS" ]]; then
  python3 "$SIM_DIR/list_short_pinpoints.py"
fi

mkdir -p "$(dirname "$LOG")"
echo "Batch start $(date -Is) jobs=$JOBS" | tee -a "$LOG"

python3 - "$JOBS" "$SIM_DIR" "$LOG" <<'PY'
import json, os, subprocess, sys, time
from pathlib import Path

jobs_path, sim_dir, log_path = sys.argv[1:]
jobs = json.loads(Path(jobs_path).read_text())
log = open(log_path, "a", encoding="utf-8")

def say(msg):
    print(msg, flush=True)
    log.write(msg + "\n")
    log.flush()

ok = fail = 0
for i, j in enumerate(jobs, 1):
    env = os.environ.copy()
    env.update({
        "BENCH": j["bench"],
        "BINARY": j["binary"],
        "WORKDIR": j["workdir"],
        "CMD_ARGS": j.get("cmd_args") or "",
        "FF_INSTS": str(j["start"]),
        "MAX_INSTS": str(j["length"]),
        "TRACE_NAME": j["trace_name"],
        "SKIP_REBUILD": env.get("SKIP_REBUILD", "1"),
        "TAKE_SNAPSHOT": "0",
    })
    say(
        f"\n=== [{i}/{len(jobs)}] {j['bench']} ff={j['start']} n={j['length']} "
        f"est={j['est_minutes']:.1f}m ==="
    )
    t0 = time.time()
    rc = subprocess.call(["bash", f"{sim_dir}/run-spec-writebacks.sh"], env=env)
    dt = time.time() - t0
    if rc == 0:
        ok += 1
        say(f"OK {j['trace_name']} wall={dt:.0f}s")
    else:
        fail += 1
        say(f"FAIL {j['trace_name']} rc={rc} wall={dt:.0f}s")

say(f"\nBatch done ok={ok} fail={fail} of {len(jobs)}")
log.close()
sys.exit(0 if fail == 0 else 1)
PY
