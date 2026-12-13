#!/usr/bin/env bash
# Build an SE workload, run it in gem5, write a Compresso writeback trace.
#
# Defaults: write_array. For issue #17 rewrite-heavy capture:
#   WORKLOAD=rewrite_hot TRACE_NAME=rewrite_hot bash sim/run-writebacks.sh
set -euo pipefail

SIM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SIM_DIR/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"
export GEM5_ROOT="${GEM5_ROOT:-$HOME/gem5}"
GEM5="$GEM5_ROOT/build/X86/gem5.opt"
WORKLOAD="${WORKLOAD:-write_array}"
TRACE_NAME="${TRACE_NAME:-$WORKLOAD}"
OUT_DIR="${OUT_DIR:-$REPO_DIR/data/traces/$TRACE_NAME}"
GEM5_JOBS="${GEM5_JOBS:-2}"
SKIP_REBUILD="${SKIP_REBUILD:-0}"

if [[ ! -x "$GEM5" ]]; then
  echo "gem5 is not built at $GEM5"
  echo "Run: bash sim/setup.sh"
  exit 1
fi

if [[ ! -f "$SIM_DIR/workloads/${WORKLOAD}.c" ]]; then
  echo "Missing workload source: $SIM_DIR/workloads/${WORKLOAD}.c"
  exit 1
fi

if [[ "$SKIP_REBUILD" != "1" ]]; then
  echo "Applying writeback hook (idempotent)..."
  bash "$SIM_DIR/apply-writeback-hook.sh"
  echo "Rebuilding gem5 (jobs=$GEM5_JOBS)..."
  (
    cd "$GEM5_ROOT"
    scons build/X86/gem5.opt -j "$GEM5_JOBS"
  )
else
  echo "Skipping hook/rebuild (SKIP_REBUILD=1); using existing gem5 binary"
fi

echo "Compiling $WORKLOAD for x86-64 (static)..."
mkdir -p "$SIM_DIR/workloads"
gcc -O2 -static -o "$SIM_DIR/workloads/$WORKLOAD" "$SIM_DIR/workloads/${WORKLOAD}.c"

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR/snapshot.bin" "$OUT_DIR/writebacks.bin" "$OUT_DIR/trace.json"
export COMPRESSO_SNAPSHOT_FILE="$(cd "$OUT_DIR" && pwd)/snapshot.bin"
export COMPRESSO_WB_FILE="$(cd "$OUT_DIR" && pwd)/writebacks.bin"
export COMPRESSO_WORKLOAD="$WORKLOAD"

RUN_DIR="$SIM_DIR/runs/$TRACE_NAME"
mkdir -p "$RUN_DIR"

echo "Running gem5 writeback capture ($WORKLOAD) -> $OUT_DIR"
"$GEM5" -d "$RUN_DIR" \
  "$SIM_DIR/configs/writeback_se.py" \
  "$SIM_DIR/workloads/$WORKLOAD"

python3 - <<'PY'
import json, os, platform, pathlib, struct
out = pathlib.Path(os.environ["COMPRESSO_SNAPSHOT_FILE"]).parent
wb = out / "writebacks.bin"
snap = out / "snapshot.bin"
records = wb.stat().st_size // 80 if wb.exists() else 0
rewrites = 0
unique = set()
if wb.exists() and records:
    data = wb.read_bytes()
    for off in range(0, records * 80, 80):
        _tick, addr, _payload = struct.unpack_from("<QQ64s", data, off)
        if addr in unique:
            rewrites += 1
        unique.add(addr)
workload = os.environ.get("COMPRESSO_WORKLOAD", "write_array")
meta = {
    "simulator": "gem5",
    "simulator_version": "26.0.0.0",
    "gem5_root": os.environ.get("GEM5_ROOT"),
    "host": platform.node(),
    "workload": workload,
    "workload_source": f"sim/workloads/{workload}.c",
    "config": "sim/configs/writeback_se.py",
    "cpu": "X86TimingSimpleCPU",
    "clock": "1GHz",
    "l1i": "16KiB",
    "l1d": "16KiB",
    "l2": "64KiB",
    "cache_line_bytes": 64,
    "mem": "DDR3_1600_8x8",
    "mem_range": "32MiB",
    "snapshot_file": "snapshot.bin",
    "writebacks_file": "writebacks.bin",
    "writeback_record_bytes": 80,
    "writeback_fields": ["u64 tick", "u64 phys_addr", "64 B data"],
    "note": "tick is gem5 curTick(), not a CPU cycle counter",
    "snapshot_bytes": snap.stat().st_size if snap.exists() else 0,
    "writeback_bytes": wb.stat().st_size if wb.exists() else 0,
    "writeback_records": records,
    "unique_lines": len(unique),
    "same_line_rewrites": rewrites,
}
(out / "trace.json").write_text(json.dumps(meta, indent=2) + "\n")
print(f"Wrote {out / 'trace.json'}")
print(
    f"snapshot_bytes={meta['snapshot_bytes']} "
    f"writeback_records={meta['writeback_records']} "
    f"same_line_rewrites={meta['same_line_rewrites']}"
)
PY

echo
python3 "$SIM_DIR/read_writebacks.py" "$OUT_DIR/writebacks.bin" || true
echo
python3 "$SIM_DIR/stub_replay.py" "$OUT_DIR/writebacks.bin" || true
echo
echo "Trace directory: $OUT_DIR"
