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
| Fig. 2 compression ratio, average (BPC + LinePack) | 2.02× (1.85× without zeusmp) | 1.81× (1.76× without zeusmp) |
| Page ratio, 8 page sizes | 1.85× | 1.72× (1.60× geometric mean) |
| Effective capacity | +85% | +72%; +66% counting 64 B metadata per page |
| 4 page sizes instead of 8 | 1.59× | 1.58× |
| 8 line sizes instead of 4 | +14% | +13.9% |
| LCP packing vs LinePack | −12.4% (Fig. 2 bars) | −10.5% |
| Lines split across 64 B, bins 0/22/44/64 | 30.9% | 27.4% |
| Lines split across 64 B, bins 0/8/32/64 | 3.2% | 6.1% |
| Aligned packing with holes vs packed | −23% | −13.6% |
| No-transform path added to BPC | +13% memory saved | +5.6% memory saved |

#### Where the Fig. 2 gap comes from, per benchmark

Contribution = (ours − paper) / 30: how much each benchmark moves the 30-benchmark average. Share = contribution / total gap (BPC + LinePack gap −0.214, BPC + LCP gap −0.134); negative shares offset the gap. Sorted by BPC + LinePack contribution. Source: `results/fig2_30/validation_w64.csv`.

| Benchmark | LinePack: ours | Paper | Contribution | Share | LCP: ours | Paper | Contribution | Share |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **zeusmp** | 3.34 | 7.21 | −0.129 | 60% | 3.00 | 6.06 | −0.102 | 76% |
| Forestfire | 1.29 | 2.46 | −0.039 | 18% | 1.09 | 1.74 | −0.022 | 16% |
| gromacs | 1.60 | 2.49 | −0.030 | 14% | 1.55 | 2.20 | −0.022 | 16% |
| libquantum | 1.32 | 2.19 | −0.029 | 13% | 1.31 | 1.88 | −0.019 | 14% |
| tonto | 1.05 | 1.71 | −0.022 | 10% | 1.03 | 1.57 | −0.018 | 13% |
| povray | 1.58 | 2.19 | −0.020 | 10% | 1.18 | 1.92 | −0.025 | 18% |
| sphinx3 | 1.20 | 1.70 | −0.017 | 8% | 1.18 | 1.50 | −0.011 | 8% |
| cactusADM | 1.59 | 2.02 | −0.014 | 7% | 1.58 | 1.90 | −0.011 | 8% |
| hmmer | 1.06 | 1.46 | −0.013 | 6% | 1.01 | 1.42 | −0.014 | 10% |
| Pagerank | 1.37 | 1.74 | −0.012 | 6% | 1.36 | 1.34 | +0.001 | 0% |
| omnetpp | 1.38 | 1.74 | −0.012 | 6% | 1.08 | 1.32 | −0.008 | 6% |
| namd | 1.44 | 1.74 | −0.010 | 5% | 1.43 | 1.66 | −0.008 | 6% |
| soplex | 1.76 | 2.04 | −0.009 | 4% | 1.57 | 1.70 | −0.004 | 3% |
| bzip2 | 2.62 | 2.89 | −0.009 | 4% | 2.56 | 2.84 | −0.009 | 7% |
| bwaves | 1.07 | 1.30 | −0.008 | 4% | 1.05 | 1.12 | −0.002 | 2% |
| gcc | 1.94 | 2.12 | −0.006 | 3% | 1.62 | 1.71 | −0.003 | 2% |
| h264ref | 2.94 | 3.09 | −0.005 | 2% | 2.63 | 2.49 | +0.005 | −4% |
| Graph500 | 2.07 | 2.19 | −0.004 | 2% | 2.05 | 1.77 | +0.009 | −7% |
| perlbench | 1.22 | 1.31 | −0.003 | 1% | 1.08 | 1.15 | −0.002 | 2% |
| leslie3d | 2.04 | 2.08 | −0.001 | 1% | 2.03 | 1.99 | +0.001 | −1% |
| mcf | 1.00 | 1.00 | +0.000 | 0% | 1.00 | 1.00 | +0.000 | 0% |
| lbm | 1.02 | 1.00 | +0.001 | 0% | 1.00 | 1.00 | +0.000 | 0% |
| gobmk | 2.18 | 2.10 | +0.003 | −1% | 1.83 | 1.71 | +0.004 | −3% |
| milc | 1.13 | 1.00 | +0.004 | −2% | 1.04 | 1.00 | +0.001 | −1% |
| calculix | 1.60 | 1.34 | +0.009 | −4% | 1.57 | 1.27 | +0.010 | −8% |
| xalancbmk | 1.54 | 1.14 | +0.013 | −6% | 1.24 | 1.07 | +0.006 | −4% |
| sjeng | 2.40 | 1.92 | +0.016 | −7% | 1.81 | 1.37 | +0.015 | −11% |
| GemsFDTD | 1.83 | 1.07 | +0.025 | −12% | 1.64 | 1.06 | +0.019 | −14% |
| astar | 3.59 | 2.32 | +0.042 | −20% | 2.23 | 1.83 | +0.013 | −10% |
| gamess | 4.23 | 2.27 | +0.065 | −30% | 3.97 | 2.17 | +0.060 | −45% |
| **Average** | 1.81 | 2.03 | −0.214 | 100% | 1.62 | 1.76 | −0.134 | 100% |

zeusmp alone is 60% of the LinePack gap and 76% of the LCP gap. Without it the LinePack gap falls from −10.6% to −4.8%, but that closer average is partly cancellation: the 20 benchmarks below the paper pull the average by −0.393, the 9 above it push by +0.179 (gamess, astar and GemsFDTD most). Graph500, run as the same program as in the paper, is within 5% (2.07 vs 2.19).

#### Snapshot timing

The table above uses one dump per benchmark, taken at a wall-clock time (t1, mostly 45 s). Instead, the paper (§VI-B, C) samples by instruction count at **10 CompressPoints of 200M instructions** per benchmark. It doesn't publish their offsets. It counts only resident pages (from `/proc` `pagemap` and `kpageflags`), as we do, so which memory is counted is probably not a cause of the gap.

- **Wall-clock dump times (t0 / t1 / t2):** the BPC + LinePack average goes 1.99 / 1.81 / 1.66 (paper 2.03). The dump time alone moves the average more than the whole gap. 9 benchmarks change by more than 10% over the run, mostly arrays that start zeroed and fill (zeusmp 5.44 → 1.59, GemsFDTD 5.37 → 1.04).
- **SimPoint offsets** (`scripts/collect_insn_dumps.py --points pinpoints`): the university SPEC package ships SimPoints for these exact binaries and inputs (`data/spec2006/pinpoints_64/`). Every offset falls inside our measured run lengths, which go up to 4.2 T instructions. The run was stopped early: 73 of 104 dumps, covering 19 of the 26 benchmarks. Using SimPoints where we have them and t1 for the rest:

| Average (line ratio) | t1 | SimPoints estimate | Paper |
| --- | --- | --- | --- |
| BPC + LinePack, all 30 | 1.81 | 1.74 | 2.03 |
| BPC + LinePack, without zeusmp | 1.76 | 1.73 | 1.85 |
| BPC + LCP, all 30 | 1.62 | 1.58 | 1.76 |
| BPC + LCP, without zeusmp | 1.58 | 1.57 | 1.61 |

What this shows:
- **The average hardly moves.** Per benchmark, 7 move closer to the paper and 3 further away, and the mean |ours − paper| goes from 0.72 to 0.68. GemsFDTD lands on its bar: 1.04 vs 1.07.
- **zeusmp moves further away** (1.92 vs 7.21). The paper's zeusmp must come from a much more zero-filled region.
- **sjeng's first SimPoint is left out.** It sits 0.35 G instructions in, during setup: 41×, which would put sjeng at 13.2.
- **Some gaps aren't about timing.** gromacs, libquantum, tonto and hmmer stay put at every sampling point, so their gaps come from the binaries, the inputs or the model choices.

### Dynamic model

Full Compresso (inflation room, predictor, expansion, metadata half entries, with and without repacking) replayed on writeback traces built from three memory dumps per benchmark.

| Measure | Paper | Ours | Verdict |
| --- | --- | --- | --- |
| Compression lost with repacking (Fig. 7) | 2.6% | 1.9% | Matches |
| Compression lost without repacking | 24% | 7.2% | Lower: traces cover only 15–90 s of each run |
| Effective capacity at the end of the trace | +85% | +55% | Lower: GemsFDTD and zeusmp fill zeroed arrays as they run |
| Ratio at the start of the trace | — | 1.86× | Matches the static model per benchmark |
| Extra accesses per access, final Fig. 6 bar | 0.15 | 0.50 | Not comparable: dump traces have no reads |
| Predictor false positives / false negatives | 19% / 22.5% | 2.8% / 0% | Not comparable: trace order makes overflows easy to predict |
