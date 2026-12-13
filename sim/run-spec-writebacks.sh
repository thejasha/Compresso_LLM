#!/usr/bin/env bash
# Capture gem5 LLC writebacks from a SPEC2006 binary (issue #18).
#
# Default: mcf, 10M instructions, no full-DRAM snapshot (too large for 2 GiB).
# Course SPEC pack lives next to the repo by default:
#   ../spec2006/  (i.e. Downloads/752/spec2006)
#
# Example:
#   SKIP_REBUILD=1 bash sim/run-spec-writebacks.sh
#   SKIP_REBUILD=1 MAX_INSTS=10000000 BENCH=mcf bash sim/run-spec-writebacks.sh
#
# PinPoints (course ../spec2006/spec_pin_points_10M.txt):
#   Earliest mcf 10M region: weight=19 icount=17360000000 length=10000000
# Default FF_INSTS is that icount; MAX_INSTS=10M detailed capture after switch.
#
#   SKIP_REBUILD=1 bash sim/run-spec-writebacks.sh
#   SKIP_REBUILD=1 FF_INSTS=17360000000 MAX_INSTS=10000000 bash sim/run-spec-writebacks.sh
set -euo pipefail

SIM_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SIM_DIR/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"
export GEM5_ROOT="${GEM5_ROOT:-$HOME/gem5}"
GEM5="$GEM5_ROOT/build/X86/gem5.opt"

SPEC_ROOT="${SPEC_ROOT:-$(cd "$REPO_DIR/.." && pwd)/spec2006}"
BENCH="${BENCH:-mcf}"
# Prefer 64-bit static binary from the course pack.
BINARY="${BINARY:-$SPEC_ROOT/$BENCH/${BENCH}_base.x86_64_sse}"
# Empty CMD_ARGS must stay empty (do not use :- with a default of inp.in).
CMD_ARGS="${CMD_ARGS-}"
WORKDIR="${WORKDIR:-$SPEC_ROOT/$BENCH}"
MEM_SIZE="${MEM_SIZE:-2GiB}"
FF_INSTS="${FF_INSTS:-0}"
MAX_INSTS="${MAX_INSTS:-10000000}"
# Force atomic when capturing PinPoint windows so wall-time matches our estimates
# (timing mode at ff=0 is ~50x slower and blows the 15-minute budget).
CPU_MODE="${CPU_MODE:-atomic}"
TRACE_NAME="${TRACE_NAME:-${BENCH}_ff${FF_INSTS}_n${MAX_INSTS}}"
OUT_DIR="${OUT_DIR:-$REPO_DIR/data/traces/$TRACE_NAME}"
GEM5_JOBS="${GEM5_JOBS:-2}"
SKIP_REBUILD="${SKIP_REBUILD:-0}"
# Full DRAM dump for 2GiB is huge; default off for SPEC timing runs.
TAKE_SNAPSHOT="${TAKE_SNAPSHOT:-0}"

if [[ ! -x "$GEM5" ]]; then
  echo "gem5 is not built at $GEM5"
  echo "Run: bash sim/setup.sh"
  exit 1
fi

if [[ ! -x "$BINARY" ]]; then
  echo "Missing SPEC binary: $BINARY"
  echo "Set SPEC_ROOT / BINARY. Expected course unpack at: $SPEC_ROOT"
  exit 1
fi

if [[ ! -d "$WORKDIR" ]]; then
  echo "Missing workdir: $WORKDIR"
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

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR/snapshot.bin" "$OUT_DIR/writebacks.bin" "$OUT_DIR/trace.json"
export COMPRESSO_WB_FILE="$(cd "$OUT_DIR" && pwd)/writebacks.bin"
export COMPRESSO_WORKLOAD="$BENCH"
export COMPRESSO_MEM_SIZE="$MEM_SIZE"
export COMPRESSO_FF_INSTS="$FF_INSTS"
export COMPRESSO_MAX_INSTS="$MAX_INSTS"
export COMPRESSO_BINARY="$BINARY"
export COMPRESSO_CMD_ARGS="$CMD_ARGS"
export COMPRESSO_WORKDIR="$WORKDIR"
export COMPRESSO_TRACE_NAME="$TRACE_NAME"
unset COMPRESSO_SNAPSHOT_FILE || true
if [[ "$TAKE_SNAPSHOT" == "1" ]]; then
  export COMPRESSO_SNAPSHOT_FILE="$(cd "$OUT_DIR" && pwd)/snapshot.bin"
  echo "Snapshot enabled -> $COMPRESSO_SNAPSHOT_FILE (size ~= $MEM_SIZE)"
else
  echo "Snapshot disabled (TAKE_SNAPSHOT=0); writebacks only"
fi

RUN_DIR="$SIM_DIR/runs/$TRACE_NAME"
mkdir -p "$RUN_DIR"

echo "Running gem5 SPEC capture ($BENCH) ff=$FF_INSTS maxinsts=$MAX_INSTS mem=$MEM_SIZE -> $OUT_DIR"
echo "binary=$BINARY"
echo "cwd=$WORKDIR args=$CMD_ARGS"
START_TS=$(date +%s)

"$GEM5" -d "$RUN_DIR" \
  "$SIM_DIR/configs/writeback_se.py" \
  "$BINARY" \
  --cmd-args="$CMD_ARGS" \
  --cwd="$WORKDIR" \
  --mem-size="$MEM_SIZE" \
  --ff-insts="$FF_INSTS" \
  --maxinsts="$MAX_INSTS" \
  --cpu-mode="$CPU_MODE"

END_TS=$(date +%s)
ELAPSED=$((END_TS - START_TS))
export COMPRESSO_WALL_SECONDS="$ELAPSED"
echo "Wall time: ${ELAPSED}s"

python3 - <<'PY'
import json, os, platform, pathlib, struct, time
out = pathlib.Path(os.environ["COMPRESSO_WB_FILE"]).parent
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
bench = os.environ.get("COMPRESSO_WORKLOAD", "mcf")
meta = {
    "simulator": "gem5",
    "simulator_version": "26.0.0.0",
    "gem5_root": os.environ.get("GEM5_ROOT"),
    "host": platform.node(),
    "workload": bench,
    "workload_source": "SPEC2006 course binaries (UW license; not in git)",
    "binary": os.environ.get("COMPRESSO_BINARY"),
    "cmd_args": os.environ.get("COMPRESSO_CMD_ARGS"),
    "workdir": os.environ.get("COMPRESSO_WORKDIR"),
    "config": "sim/configs/writeback_se.py",
    "cpu": "AtomicSimpleCPU" if int(os.environ.get("COMPRESSO_FF_INSTS", "0")) else "X86TimingSimpleCPU",
    "clock": "1GHz",
    "l1i": "16KiB",
    "l1d": "16KiB",
    "l2": "64KiB",
    "cache_line_bytes": 64,
    "mem": "DDR3_1600_8x8",
    "mem_range": os.environ.get("COMPRESSO_MEM_SIZE"),
    "ff_insts": int(os.environ.get("COMPRESSO_FF_INSTS", "0")),
    "max_insts": int(os.environ.get("COMPRESSO_MAX_INSTS", "0")),
    "wall_seconds": int(os.environ.get("COMPRESSO_WALL_SECONDS", "0")),
    "pinpoint_note": (
        "Silent atomic FF to ff_insts (PinPoint start), then enable "
        "writeback log for max_insts. Default mcf start 17360000000 from "
        "spec_pin_points_10M.txt ALT2 weight=19. Atomic+caches used when "
        "ff-insts>0 because TimingSimpleCPU cannot reach ~1e10 instr."
    ),
    "snapshot_file": "snapshot.bin" if snap.exists() else None,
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
    f"wall_s={meta['wall_seconds']} "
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
echo "Timed FF=${FF_INSTS} + detailed=${MAX_INSTS} in ${ELAPSED}s wall time"
