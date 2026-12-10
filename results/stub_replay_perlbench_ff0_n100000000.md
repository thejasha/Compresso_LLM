# Stub replay: `perlbench_ff0_n100000000`

Fake compressor only (not real BPC). Proves the trace can drive a
control vs Compresso-style comparison.

- writebacks file: `/mnt/c/Users/Jack Mertes/Downloads/752/Compresso_LLM/data/traces/perlbench_ff0_n100000000/writebacks.bin`
- records: **278406**
- unique lines: **91241**
- same-line rewrites: **187165**

| Mode | Extra trips (overflows) | Lines touched |
|---|---:|---:|
| Control (naive) | 19461 | 91241 |
| Compresso stub | 3304 | 91241 |

If Compresso stub trips < control trips, the inflation-room idea is
visible even with this toy size model.

Replace `fake_size` with the real compressor when the group model is ready.
