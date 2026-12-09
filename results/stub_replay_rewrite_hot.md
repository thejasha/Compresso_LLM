# Stub replay: `rewrite_hot`

Fake compressor only (not real BPC). Proves the trace can drive a
control vs Compresso-style comparison.

- writebacks file: `/mnt/c/Users/Jack Mertes/Downloads/752/Compresso_LLM/data/traces/rewrite_hot/writebacks.bin`
- records: **11688**
- unique lines: **2209**
- same-line rewrites: **9479**

| Mode | Extra trips (overflows) | Lines touched |
|---|---:|---:|
| Control (naive) | 7429 | 2209 |
| Compresso stub | 5380 | 2209 |

If Compresso stub trips < control trips, the inflation-room idea is
visible even with this toy size model.

Replace `fake_size` with the real compressor when the group model is ready.
