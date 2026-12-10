# Benchmark environment

The machine and software used for the static and dynamic validation runs (2026-12-09, code at `ab600cb` on `compresso/validate`).

## Hardware

| Item | Value |
| --- | --- |
| CPU | Intel Core i7-13700KF (13th gen): 16 cores (8 P + 8 E), 24 threads, up to 5.4 GHz |
| Caches | L1d 640 KiB total, L2 24 MiB total, L3 30 MiB shared |
| Memory | 32 GB (31 GiB usable) |

## Operating system

| Item | Value | Why it matters |
| --- | --- | --- |
| OS | Arch Linux (rolling) | |
| Kernel | Linux 7.3.5-arch1-1 | |
| Transparent huge pages | `always` | Huge pages change which zero pages count as resident in the dumps |
| ASLR | On (`randomize_va_space` = 2) | Addresses differ between runs; traces use virtual addresses only to line up pages |
| `ptrace_scope` | 1 | The dumper reads `/proc/PID/mem` of its own child, so it must launch the benchmark |

## Software

| Item | Version |
| --- | --- |
| Python | 3.14.10 (project `.venv`) |
| GCC / G++ | 16.2.1 (20260810) |
| glibc | 2.44 (Graph500 and SNAP only; the SPEC binaries are static) |
| Graph500 | 2.1.4 (tag `graph500-2.1.4`, commit `37c12af`), `seq-csr`, `CFLAGS = -O2 -std=gnu99`, no OpenMP |
| SNAP | commit `6924a03`, built with SNAP's own flags |
| SPEC CPU2006 | University package `spec2006.tar.gz`, SHA-256 `eff924e32f2edf4a6fc997669c3d8c3d32c231a0c44eb0fdac920453c42347bb`; prebuilt `*_base.x86_64_sse` static x86-64 binaries |

## Run conditions

- Dumps were collected 6 benchmarks at a time, so dump times in seconds include contention: a benchmark reaches a given point in its run later than it would alone.
- Dump times are wall-clock seconds after launch (`scripts/bench/benchmarks.json`, `spec2006.json`), not instruction counts.
- The dynamic replays ran with 22 worker processes. They are deterministic; worker count affects only run time.

SPEC CPU2006 is licensed: get the package from the university, never commit its files.
