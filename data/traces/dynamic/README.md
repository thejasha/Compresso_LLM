# Traces for the dynamic model

Replay these four. Each directory is one gem5 writeback stream.

| Directory | Initial memory | Writebacks | Same-line rewrites | Role |
|---|---|---:|---:|---|
| `rewrite_hot` | `snapshot.bin` | 11688 | 9479 | Small unit test (synthetic, has snapshot) |
| `soplex_ff0_n100000000` | zeros (no snapshot) | 228805 | 196872 | Long SPEC stream (best overflow stress) |
| `perlbench_ff0_n100000000` | zeros (no snapshot) | 278406 | 187165 | Long SPEC stream (also rewrite-heavy) |
| `omnetpp_ff0_n100000000` | zeros (no snapshot) | 45674 | 9399 | Medium SPEC stream |

## Format

`writebacks.bin` is little-endian **80-byte** records:

| Offset | Field |
|---|---|
| 0 | `u64` tick (gem5 `curTick()`, not CPU cycles) |
| 8 | `u64` physical address (64 B aligned) |
| 16 | 64 bytes of new line data |

`trace.json` always has `initial_memory`:

- `"snapshot.bin"` — load that file as the starting memory image
- `"zeros"` — start empty; a line is zeros until its first writeback (these SPEC windows begin at instruction 0)

## Suggested order

1. `rewrite_hot` — fast sanity check  
2. `soplex_ff0_n100000000` or `perlbench_ff0_n100000000` — real traffic / overflow numbers  
3. `omnetpp_ff0_n100000000` — extra SPEC point if you want another workload  

Scratch captures (GemsFDTD, gcc, calculix, mcf smoke, …) stay under `data/traces/` and are **not** committed; only this `dynamic/` handoff folder is.
