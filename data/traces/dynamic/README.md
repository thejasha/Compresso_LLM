# Traces for the dynamic model

Replay these four. That is the full handoff set — nothing else is required for the first traffic numbers.

| Directory | Initial memory | Writebacks | Same-line rewrites | Role |
|---|---|---:|---:|---|
| `rewrite_hot` | `snapshot.bin` | 11688 | 9479 | Small unit test (synthetic, has snapshot) |
| `soplex_ff0_n100000000` | zeros (no snapshot) | 228805 | 196872 | Long SPEC stream (best overflow stress) |
| `perlbench_ff0_n100000000` | zeros (no snapshot) | 278406 | 187165 | Long SPEC stream (also rewrite-heavy) |
| `omnetpp_ff0_n100000000` | zeros (no snapshot) | 45674 | 9399 | Medium SPEC stream |

Other SPEC windows (calculix, gcc, GemsFDTD, mcf smoke) were captured locally for screening. They are **not** here: GemsFDTD barely rewrites in short windows, and calculix/gcc are weaker than the three SPEC streams above.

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

1. `rewrite_hot` — fast sanity check (snapshot path)
2. `soplex_ff0_n100000000` — primary overflow / traffic stress
3. `perlbench_ff0_n100000000` — second long SPEC point (similar stress)
4. `omnetpp_ff0_n100000000` — medium SPEC point if you want another workload

Stop after step 2 if you only need one real SPEC stream; 3 and 4 are extras, not prerequisites.
