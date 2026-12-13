# Compresso Evaluation Project

Evaluate the Compresso compression method on LLM memory data (CPU-based LLM) and on GEM5 simulations.

**Final deadline: December 15th**

## Project Workflow

```mermaid
flowchart TD
    A[Study Compresso] --> B[Implement Compresso]
    C[Set up CPU LLM] --> D[Collect LLM Memory Data]
    E[Set up GEM5]

    B --> F[Test Compresso on LLM]
    D --> F
    E --> G[Test Compresso on GEM5]
    F --> G

    F --> H[Eval Compresso on LLM]
    G --> I[Eval Compresso on GEM5]

    H --> J[Final Report & Final Presentation]
    I --> J
```

## Validation against the paper

Our Compresso model compared with the MICRO'18 paper on the same 30 benchmarks (27 SPEC CPU2006 programs, Graph500, Forestfire, Pagerank), BPC with 64-bit words. Hardware and software used: [docs/validation/environment.md](docs/validation/environment.md).

### Static model

| Claim | Paper | Ours |
| --- | --- | --- |
| Fig. 2 compression ratio, average (BPC + LinePack) | 2.02× (1.85× without zeusmp) | 1.74× (1.71× without zeusmp) |
| Page ratio, 8 page sizes | 1.85× | 1.67× (1.53× geometric mean) |
| Effective capacity | +85% | +67%; +62% counting 64 B metadata per page |
| 4 page sizes instead of 8 | 1.59× | 1.53× |
| 8 line sizes instead of 4 | +14% | +12.5% |
| LCP packing vs LinePack | −12.4% (Fig. 2 bars) | −7.6% |
| Lines split across 64 B, bins 0/22/44/64 | 30.9% | 27.5% |
| Lines split across 64 B, bins 0/8/32/64 | 3.2% | 6.9% |
| Aligned packing with holes vs packed | −23% | −13.5% |
| No-transform path added to BPC | +13% memory saved | +5.6% memory saved |

#### Where the Fig. 2 gap comes from, per benchmark

Contribution = (ours − paper) / 30: how much each benchmark moves the 30-benchmark average. Share = contribution / total gap (BPC + LinePack gap −0.289, BPC + LCP gap −0.152); negative shares offset the gap. Sorted by BPC + LinePack contribution. Source: `results/fig2_uniform3_t1/validation_w64.csv` (one dump per benchmark, half-way through its retired instructions).

| Benchmark | LinePack: ours | Paper | Contribution | Share | LCP: ours | Paper | Contribution | Share |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **zeusmp** | 2.51 | 7.21 | −0.157 | 54% | 2.25 | 6.06 | −0.127 | 83% |
| Forestfire | 1.40 | 2.46 | −0.035 | 12% | 1.16 | 1.74 | −0.019 | 13% |
| gromacs | 1.60 | 2.49 | −0.030 | 10% | 1.55 | 2.20 | −0.022 | 14% |
| libquantum | 1.32 | 2.19 | −0.029 | 10% | 1.31 | 1.88 | −0.019 | 12% |
| tonto | 1.05 | 1.71 | −0.022 | 8% | 1.03 | 1.57 | −0.018 | 12% |
| povray | 1.61 | 2.19 | −0.019 | 7% | 1.21 | 1.92 | −0.024 | 15% |
| sphinx3 | 1.21 | 1.70 | −0.016 | 6% | 1.18 | 1.50 | −0.011 | 7% |
| sjeng | 1.45 | 1.92 | −0.016 | 5% | 1.25 | 1.37 | −0.004 | 3% |
| cactusADM | 1.59 | 2.02 | −0.014 | 5% | 1.57 | 1.90 | −0.011 | 7% |
| omnetpp | 1.32 | 1.74 | −0.014 | 5% | 1.02 | 1.32 | −0.010 | 6% |
| hmmer | 1.06 | 1.46 | −0.013 | 5% | 1.02 | 1.42 | −0.013 | 9% |
| Pagerank | 1.42 | 1.74 | −0.011 | 4% | 1.28 | 1.34 | −0.002 | 1% |
| astar | 2.01 | 2.32 | −0.010 | 4% | 1.77 | 1.83 | −0.002 | 1% |
| namd | 1.44 | 1.74 | −0.010 | 3% | 1.43 | 1.66 | −0.008 | 5% |
| gcc | 1.87 | 2.12 | −0.008 | 3% | 1.60 | 1.71 | −0.004 | 2% |
| bwaves | 1.05 | 1.30 | −0.008 | 3% | 1.04 | 1.12 | −0.003 | 2% |
| soplex | 1.79 | 2.04 | −0.008 | 3% | 1.62 | 1.70 | −0.003 | 2% |
| h264ref | 2.96 | 3.09 | −0.004 | 2% | 2.65 | 2.49 | +0.005 | −3% |
| bzip2 | 2.76 | 2.89 | −0.004 | 2% | 2.68 | 2.84 | −0.005 | 3% |
| Graph500 | 2.09 | 2.19 | −0.003 | 1% | 2.07 | 1.77 | +0.010 | −7% |
| perlbench | 1.22 | 1.31 | −0.003 | 1% | 1.08 | 1.15 | −0.002 | 2% |
| calculix | 1.30 | 1.34 | −0.001 | 0% | 1.28 | 1.27 | +0.000 | −0% |
| leslie3d | 2.05 | 2.08 | −0.001 | 0% | 2.04 | 1.99 | +0.002 | −1% |
| GemsFDTD | 1.04 | 1.07 | −0.001 | 0% | 1.03 | 1.06 | −0.001 | 1% |
| mcf | 1.00 | 1.00 | +0.000 | 0% | 1.00 | 1.00 | +0.000 | 0% |
| lbm | 1.02 | 1.00 | +0.001 | −0% | 1.00 | 1.00 | +0.000 | −0% |
| milc | 1.07 | 1.00 | +0.002 | −1% | 1.07 | 1.00 | +0.002 | −2% |
| gobmk | 2.34 | 2.10 | +0.008 | −3% | 2.07 | 1.71 | +0.012 | −8% |
| xalancbmk | 1.53 | 1.14 | +0.013 | −5% | 1.23 | 1.07 | +0.005 | −3% |
| gamess | 6.09 | 2.27 | +0.127 | −44% | 5.69 | 2.17 | +0.117 | −77% |
| **Average** | 1.74 | 2.03 | −0.289 | 100% | 1.61 | 1.76 | −0.152 | 100% |

zeusmp alone is 54% of the LinePack gap and 83% of the LCP gap. Without it the LinePack gap falls from −14.3% to −7.4%, but that closer average is partly cancellation: the 23 benchmarks below the paper pull the average by −0.284, the 5 above it push by +0.151 (gamess most). Graph500, run as the same program as in the paper, is within 5% (2.09 vs 2.19).

#### Snapshot timing

The table above uses one dump per benchmark, taken half-way through its retired instructions (t1; the dumps are at 1/6, 1/2 and 5/6 of each run, `scripts/collect_insn_dumps.py --points uniform:3`). An earlier version dumped at wall-clock times (mostly 15, 45 and 90 s) and gave 1.81. The paper (§VI-B, C) samples by instruction count at **10 CompressPoints of 200M instructions** per benchmark and doesn't publish their offsets. It counts only resident pages (from `/proc` `pagemap` and `kpageflags`), as we do, so which memory is counted is probably not a cause of the gap.

| Average (line ratio) | t0 (1/6) | t1 (1/2) | t2 (5/6) | SimPoints estimate | Paper |
| --- | --- | --- | --- | --- | --- |
| BPC + LinePack, all 30 | 1.99 | 1.74 | 1.64 | 1.79 | 2.03 |
| BPC + LinePack, without zeusmp | 1.87 | 1.71 | 1.64 | 1.79 | 1.85 |
| BPC + LCP, all 30 | 1.79 | 1.61 | 1.52 | 1.63 | 1.76 |
| BPC + LCP, without zeusmp | 1.69 | 1.58 | 1.53 | 1.62 | 1.61 |

SimPoints estimate: the SimPoint offsets the university SPEC package ships for these binaries (`data/spec2006/pinpoints_64/`), weighted, for the 26 benchmarks that have them; the t0–t2 mean for the other 4.

What this shows:
- **The point in the run moves the average more than the whole gap** (1.99 → 1.64). 8 benchmarks change by more than 10% over the run, mostly arrays that start zeroed and fill (zeusmp 5.35 → 1.35, GemsFDTD 1.81 → 1.04).
- **Three evenly spaced points match SimPoints on average** (1.83 vs 1.83 on the 26 benchmarks with SimPoints), and came within 3% of a dense whole-run average on gcc, gobmk and sjeng, where SimPoints were up to 39% off (sjeng).
- **zeusmp stays far from the paper** at every point (7.21 in the paper). The paper's zeusmp must come from a much more zero-filled region.
- **Some gaps aren't about timing.** gromacs, libquantum, tonto and hmmer stay put at every sampling point, so their gaps come from the binaries, the inputs or the model choices.

### Dynamic model

Full Compresso (inflation room, predictor, expansion, metadata half entries, with and without repacking) replayed on writeback traces built from three memory dumps per benchmark (at 1/6, 1/2 and 5/6 of its instructions). Results: `results/fig6_uniform3/`.

| Measure | Paper | Ours | Verdict |
| --- | --- | --- | --- |
| Compression lost with repacking (Fig. 7) | 2.6% | 2.0% | Matches |
| Compression lost without repacking | 24% | 5.3% | Lower: dump traces keep only final values, so most intermediate overflows are lost |
| Effective capacity at the end of the trace | +85% | +55% | Lower: our end ratio is 1.55× vs 1.85× |
| Ratio at the start of the trace | — | 1.88× | Matches the static model per benchmark |
| Extra accesses per access, final Fig. 6 bar | 0.15 | 0.47 | Not comparable: dump traces have no reads |
| Predictor false positives / false negatives | 19% / 22.5% | 2.5% / 0% | Not comparable: trace order makes overflows easy to predict |
