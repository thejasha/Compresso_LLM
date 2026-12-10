# gem5 on either computer

These scripts are the hardware side of the project. They are the same on this laptop and on a CAE Linux machine. gem5 itself is not in git. `setup.sh` downloads and builds it on the machine you are sitting at.

Progress for reports: [`notes/hardware.md`](../notes/hardware.md).

## Commands

```bash
bash sim/setup.sh          # clone/build gem5 once
bash sim/run-hello.sh      # sanity check
bash sim/apply-writeback-hook.sh   # add DRAM write recorder into local gem5
bash sim/run-writebacks.sh # write_array -> data/traces/write_array/

# Issue #17: rewrite-heavy trace for the dynamic model (same-line rewrites)
WORKLOAD=rewrite_hot TRACE_NAME=rewrite_hot bash sim/run-writebacks.sh
# If gem5 is already hooked/built: SKIP_REBUILD=1 WORKLOAD=rewrite_hot bash sim/run-writebacks.sh

python3 sim/read_writebacks.py data/traces/rewrite_hot/writebacks.bin
python3 sim/stub_replay.py data/traces/rewrite_hot/writebacks.bin

# Handoff for the dynamic model team (committed bins + README):
#   data/traces/dynamic/
#   rewrite_hot, soplex, perlbench, omnetpp — see that README for format.

# Issue #18: SPEC2006 writebacks (UW course binaries; unpack next to repo as ../spec2006)
# Single bench/window (default mcf, 10M instr, atomic). FF_INSTS skips ahead before capture.
SKIP_REBUILD=1 bash sim/run-spec-writebacks.sh
# SKIP_REBUILD=1 MAX_INSTS=100000000 BENCH=soplex FF_INSTS=0 bash sim/run-spec-writebacks.sh

# Curated paper-ish set used for the dynamic handoff (no wrf; ~15 min/job budget):
SKIP_REBUILD=1 bash sim/run-curated-pinpoints.sh
```

`run-writebacks.sh` applies the hook, rebuilds gem5 if needed, runs the chosen workload, and writes:

- `snapshot.bin` — memory when the first DRAM write happens
- `writebacks.bin` — 80 B records: tick, 64 B-aligned phys addr, 64 B data
- `trace.json` — config / workload metadata

Those files stay under `data/` and are gitignored.

Config vs paper: [`notes/table3-config.md`](../notes/table3-config.md).

Stub replay (fake sizes, no real BPC yet):

```bash
python3 sim/stub_replay.py data/traces/write_array/writebacks.bin
```

## Pull and run

```bash
git clone https://github.com/thejasha/Compresso_LLM.git
cd Compresso_LLM
bash sim/setup.sh
bash sim/run-hello.sh
```

`setup.sh` needs git, python3, g++, and scons. If any are missing it prints the Ubuntu install command and stops. The build uses 2 jobs so it fits in the laptop's 7.6 GB of WSL memory. On a CAE machine with more memory:

```bash
GEM5_JOBS=4 bash sim/setup.sh
```

A finished hello run prints `Hello world` and writes `sim/runs/hello/stats.txt`. That folder is not committed.

## Useful overrides

| Variable | Default | Use |
|---|---|---|
| `GEM5_JOBS` | `2` | Compile jobs. Raise it on CAE if the machine has the memory. |
| `GEM5_ROOT` | `$HOME/gem5` | Where the gem5 source lives. This stays on the Linux disk, including under WSL, so the build is not on the Windows drive. |
| `GEM5_BRANCH` | `stable` | gem5 branch to clone. |

Use the same `GEM5_ROOT` for `setup.sh` and `run-hello.sh`.

## CAE

```bash
ssh <netid>@best-tux.cae.wisc.edu
git clone https://github.com/thejasha/Compresso_LLM.git
cd Compresso_LLM
bash sim/setup.sh
bash sim/run-hello.sh
```

Older ECE 752 setups loaded a local scons with `source /home/vhosts/ece752.ece.wisc.edu/.bashrc`. Try that if `scons` is not on the path. The long recordings belong on these machines. The hello run can stay on the laptop.
