# Stub replay: `soplex_ff0_n100000000`

Fake compressor only (not real BPC). Proves the trace can drive a
control vs Compresso-style comparison.

- writebacks file: `/mnt/c/Users/Jack Mertes/Downloads/752/Compresso_LLM/data/traces/soplex_ff0_n100000000/writebacks.bin`
- records: **228805**
- unique lines: **31933**
- same-line rewrites: **196872**

| Mode | Extra trips (overflows) | Lines touched |
|---|---:|---:|
| Control (naive) | 26672 | 31933 |
| Compresso stub | 14355 | 31933 |

If Compresso stub trips < control trips, the inflation-room idea is
visible even with this toy size model.

Replace `fake_size` with the real compressor when the group model is ready.
