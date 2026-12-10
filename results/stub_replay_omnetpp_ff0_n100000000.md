# Stub replay: `omnetpp_ff0_n100000000`

Fake compressor only (not real BPC). Proves the trace can drive a
control vs Compresso-style comparison.

- writebacks file: `/mnt/c/Users/Jack Mertes/Downloads/752/Compresso_LLM/data/traces/omnetpp_ff0_n100000000/writebacks.bin`
- records: **45674**
- unique lines: **36275**
- same-line rewrites: **9399**

| Mode | Extra trips (overflows) | Lines touched |
|---|---:|---:|
| Control (naive) | 1031 | 36275 |
| Compresso stub | 139 | 36275 |

If Compresso stub trips < control trips, the inflation-room idea is
visible even with this toy size model.

Replace `fake_size` with the real compressor when the group model is ready.
