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
