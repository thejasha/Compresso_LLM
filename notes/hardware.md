# Hardware track (gem5)

Progress log for the gem5 / writeback side of Compresso_LLM.
Use this for the progress report and final report. Keep `notes/local.md` for private notes; this file is committed.

**Owner:** Jack (simulator / hardware)  
**Branch:** `main` (dynamic handoff merged via PR #22; SPEC capture tooling follows)  
**Deadline:** December 15, 2026

## What this track contributes

Group mates can compress a **snapshot** of LLM memory and report compression ratio (capacity).
A snapshot has no updates, so it cannot show Compresso's other claim: when compressed data is rewritten and no longer fits, a plain design adds about **63%** more memory traffic, and Compresso's bookkeeping cuts that to about **15%**.

This track records each LLC writeback from gem5 (time, address, new 64 B). Replaying that recording through a control (naive compression) and through Compresso produces the **extra-traffic** comparison. That is the hardware result.

## Experiment shape

| | |
|---|---|
| **Do first** | Small write-heavy C program in gem5. Not LLM yet. No group-mate compressor required. |
| **Inputs** | Program binary, gem5 config, later: Compresso compress/overflow rules from the group |
| **gem5 outputs** | `snapshot.bin`, `writebacks.bin`, `trace.json` under `data/traces/NAME/` |
| **Replay outputs** | Overflow counts, extra memory trips (control vs Compresso), optional capacity over time |
| **Result shown** | On this workload's real updates, does Compresso cut extra memory traffic vs naive compression? |

LLM dumps stay with the LLM / capacity track. Full llama.cpp inside gem5 is usually too slow; use a small program now, and only later an LLM-like or short LLM-related run if time allows.

## Plan (depth 2)

**Before progress report (half we own alone)** — done for a first cut

1. Writeback recorder: emit the three trace files from a small gem5 run
2. Tiny Python reader that parses `writebacks.bin`
3. Short note: gem5 config vs Compresso Table III
4. Stub replay (fake compressed sizes) to test the pipeline

**After progress report / when group mates are ready**

5. Longer gem5 run
6. Replay control vs Compresso for real traffic numbers (needs their dynamic model)
7. LLM-related workload only if feasible
8. Depth 3/4 (compression inside gem5 / timing) only if time remains before Dec 15

## Done

- [x] Chose direction: depth 2 on gem5 (traces + later replay). Not full in-simulator Compresso first.
- [x] Agreed hardware contribution: writeback traces for the extra-traffic number.
- [x] Agreed first workloads are non-LLM; LLM data is not required for the first half.
- [x] Agreed progress report waits until the first writeback recording exists.
- [x] `sim/setup.sh`, `sim/run-hello.sh`, `sim/README.md` — same commands on laptop WSL or CAE.
- [x] gem5 ignored by git (`sim/gem5/`, `sim/runs/`); default build at `$HOME/gem5`.
- [x] Built gem5 stable **26.0.0.0** on the laptop (`~/gem5`).
- [x] Hello-world ran successfully (Nov 21, 2026): printed `Hello world!`; stats in `sim/runs/hello/` (local only).
- [x] Branch `sim/gem5-hello` published; top-level `README.md` left unchanged.

## Todo

### Before progress report

- [x] Small write-heavy test program for gem5 (SE mode) — `sim/workloads/write_array.c`
- [x] Record DRAM writes → `data/traces/write_array/` via hook + gem5 (152 writeback records on Nov 22; `bash sim/run-writebacks.sh` to reproduce)
- [x] Python reader for `writebacks.bin` — `sim/read_writebacks.py` (80 B: tick, addr, 64 B data)
- [x] Document gem5 config vs Compresso Table III — `notes/table3-config.md`
- [x] Stub replay on the real trace — `sim/stub_replay.py` → `results/stub_replay_write_array.md`

### After progress report (GitHub)

- [x] [#5](https://github.com/thejasha/Compresso_LLM/issues/5) First-cut writeback tooling — **closed / done**
- [x] [#17](https://github.com/thejasha/Compresso_LLM/issues/17) Rewrite-heavy gem5 writeback trace — `rewrite_hot`: 11688 records, **9479** same-line rewrites (`data/traces/rewrite_hot/`)
- [x] [#18](https://github.com/thejasha/Compresso_LLM/issues/18) **SPEC writeback traces in gem5** via PinPoint-style windows — curated set captured; best streams handed off in `data/traces/dynamic/`. **Not zsim.**
- [ ] LLM-related recording if feasible; depth 3/4 only if Dec 15 still has slack

**Status (2026-12-09):** Static OK. Dynamic handoff on `main`: `rewrite_hot` + soplex/perlbench/omnetpp. SPEC binaries stay at `../spec2006` (not in git). Capture tooling: `sim/run-spec-writebacks.sh`, `sim/run-curated-pinpoints.sh`.

## Trace format (agreed with the group)

Working captures: `data/traces/NAME/` (bins stay local).

The set to replay is `data/traces/dynamic/`: `rewrite_hot` (has `snapshot.bin`), `soplex_ff0_n100000000`, `perlbench_ff0_n100000000`, and `omnetpp_ff0_n100000000` (SPEC windows have no snapshot; memory starts at zero). See `data/traces/dynamic/README.md`. Smoke runs stay out of that folder.

| File | Contents |
|---|---|
| `snapshot.bin` | Raw memory at trace start (64 B lines), same idea as LLM dumps |
| `writebacks.bin` | Little-endian records: `u64 cycle`, `u64 phys_addr` (64 B aligned), `64 B data` (80 B each) |
| `trace.json` | Simulator, version, config, workload, instruction count, optional address tags |

## Machines

| Machine | Role |
|---|---|
| Laptop WSL | Build gem5 (`GEM5_JOBS=2`), hello-world, first small traces |
| CAE (`best-tux.cae.wisc.edu`) | Faster rebuild (`GEM5_JOBS=4` if memory allows), longer runs |

```bash
bash sim/setup.sh
bash sim/run-hello.sh
```

## Report bullets (keep current)

**Progress report (target once first recording exists)**

- Hardware goal: writeback traces for Compresso traffic, not only capacity
- gem5 builds and hello-world works on the laptop
- Scripts in `sim/` for laptop and CAE
- First writeback trace from `write_array`: 152 records in `data/traces/write_array/` (local; gitignored bins)
- Config vs Compresso Table III documented in `notes/table3-config.md` (64 B lines match; caches/CPU smaller on purpose)
- Stub replay proves control vs Compresso-style comparison on that trace (`sim/stub_replay.py`)
- Next after progress report: longer runs, real compressor replay, closer-to-Table-III configs on CAE

**Final report (fill as results appear)**

- Method: one gem5 recording, two replays (naive vs Compresso)
- Workloads used (small program first; any LLM-related later)
- Extra-traffic and capacity numbers vs control
- Limits: what we did not put inside gem5; what waited on the Python model

## Log

| Date | Note |
|---|---|
| 2026-11-21 | Direction, `sim/` scripts, gem5 build, hello-world OK, branch `sim/gem5-hello` |
| 2026-11-22 | Clarified control vs Compresso; first half without LLM / without group compressor; this note created |
| 2026-11-22 | Started writeback capture: write_array workload, gem5 AbstractMemory hook, run script, Python reader |
| 2026-11-22 | First real trace: `data/traces/write_array/` with 152 writebacks + 32 MiB snapshot |
| 2026-11-23 | Table III comparison note; stub replay on write_array trace |
| 2026-12-09 | Filed hardware follow-ups #17–#19; progress comment on #5 |
| 2026-12-09 | Merged `sim/gem5-hello` to main (PR #20); started `sim/rewrite-hot` for #17 |
| 2026-12-09 | #17 done: `rewrite_hot` trace — 11688 writebacks, 9479 same-line rewrites; stub replay → `results/stub_replay_rewrite_hot.md` |
| 2026-12-09 | Plan lock: static OK; group uses `rewrite_hot` for dynamic; paper compare via SPEC traces in gem5 (skip zsim). Branch `sim/table3-cae`. |
| 2026-12-09 | Added `sim/run-spec-writebacks.sh` + config flags (`--maxinsts`, `--mem-size`, `--cwd`); start with 10M-instr timing run on mcf. |
| 2026-12-09 | mcf 10M-instr timing capture: **143 s** wall, 29127 writebacks, 0 same-line rewrites (cold start / early phase). Trace `data/traces/mcf_10000000/`. |
| 2026-12-09 | PinPoint path: atomic silent FF then capture (switchCpus timing failed; atomic+caches works). FF rate ~1.25e6 inst/s → earliest mcf PinPoint ~17.36e9 ≈ **~4 h** FF + 10M capture. |
| 2026-12-09 | Plan: capture every PinPoint with start+len ≲ 1.1e9 (~15 min atomic) now (`sim/short_pinpoints.json`, 23 jobs). Longer points (`sim/long_pinpoints.json`) later on CAE in parallel. |
| 2026-12-09 | Curated traces (no wrf; one long window/bench): GemsFDTD/soplex/omnetpp/perlbench 100M @0, calculix 100M@100M, gcc 10M@1.09B — `sim/curated_pinpoints.json`. |
| 2026-12-09 | Curated batch **6/6 OK** (~73 min). Best dynamic: soplex (229k wb / 197k rewrites), perlbench (278k / 187k); omnetpp/calculix/gcc usable; GemsFDTD weak for overflows. |
| 2026-12-09 | Closed #19 (not planned). It handed dynamic replay to the group. That work stays on the compresso track (#6); hardware issues stay on gem5 traces. |
| 2026-12-09 | Dynamic handoff folder: `data/traces/dynamic/` with `rewrite_hot`, `soplex_ff0_n100000000`, `perlbench_ff0_n100000000`, `omnetpp_ff0_n100000000`. Smoke runs stay local. |
| 2026-12-09 | Merged PR #22 (dynamic traces on `main`). Spec capture scripts + gitignore cleanup so scratch traces no longer show as dirty. |
