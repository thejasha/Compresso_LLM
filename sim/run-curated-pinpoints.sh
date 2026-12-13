#!/usr/bin/env bash
# Lean paper-facing SPEC writeback captures (no wrf, one window per bench).
#   SKIP_REBUILD=1 bash sim/run-curated-pinpoints.sh
set -euo pipefail

SIM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SIM_DIR/.." && pwd)"
JOBS="${JOBS:-$SIM_DIR/curated_pinpoints.json}"
LOG="${LOG:-$REPO_DIR/data/traces/curated_pinpoints_batch.log}"
SKIP_REBUILD="${SKIP_REBUILD:-1}"
export SKIP_REBUILD CPU_MODE="${CPU_MODE:-atomic}" TAKE_SNAPSHOT="${TAKE_SNAPSHOT:-0}"

mkdir -p "$(dirname "$LOG")"
echo "Curated batch start $(date -Is)" | tee -a "$LOG"

python3 - "$JOBS" "$SIM_DIR" "$LOG" <<'PY'
import json, os, subprocess, sys, time
from pathlib import Path

jobs = json.loads(Path(sys.argv[1]).read_text())
sim_dir, log_path = sys.argv[2], sys.argv[3]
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
        "CPU_MODE": env.get("CPU_MODE", "atomic"),
        "TAKE_SNAPSHOT": env.get("TAKE_SNAPSHOT", "0"),
    })
    say(f"\n=== [{i}/{len(jobs)}] {j['bench']} ff={j['start']} n={j['length']} "
        f"est~{j.get('est_minutes', '?')}m :: {j.get('note','')} ===")
    t0 = time.time()
    rc = subprocess.call(["bash", f"{sim_dir}/run-spec-writebacks.sh"], env=env)
    dt = time.time() - t0
    if rc == 0:
        ok += 1
        say(f"OK {j['trace_name']} wall={dt:.0f}s")
    else:
        fail += 1
        say(f"FAIL {j['trace_name']} rc={rc} wall={dt:.0f}s")

say(f"\nCurated batch done ok={ok} fail={fail} of {len(jobs)}")
log.close()
raise SystemExit(0 if fail == 0 else 1)
PY
