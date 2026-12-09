# Compresso notes: the architecture around BPC

Source: Choukse, Erez, Alameldeen, *Compresso: Pragmatic Main Memory Compression*, MICRO 2018, `papers/micro18_compresso.pdf`. Page numbers below are the paper's own.

`bpc.md` covers the line compressor. This file covers what Compresso adds around it: how lines are packed into pages, the metadata entry, and the data-movement optimizations. The **page-overflow predictor** is one of those optimizations (Fig. 5b).

---

## READ FIRST: one memory snapshot vs. a stream of accesses

> **A single memory dump tells us what is in memory. It can't tell us how memory changes.**
> Everything about *compression ratio and layout* works on one dump.
> Everything about *overflows, the predictor and data movement* needs a **stream of writes over time**.
> The metadata cache needs a stream of **all** accesses, reads included.

### Single snapshot (one dump), Python, works with what `cli.py` reads today

| Feature | What we compute | Paper ref |
|---|---|---|
| BPC line compression | size of each 64 B line, binned to 0/8/32/64 B *(done: `bpc.py`)* | §II-A |
| Page model (LinePack) | 64 lines per 4 KB page; page bytes = sum of line bins → `ceil(/512)` chunks, max 8 | §II-C, §II-D |
| **Page-level compression ratio** | 4 KB / allocated chunks: the number the paper reports (1.85×) | §II-D |
| Zero pages | all-zero page uses 0 chunks (zero flag) | §III |
| Metadata overhead | 64 B per page (1.6%), optionally included in the ratio | §III |
| Split-access lines | lines whose LinePack offset crosses a 64 B boundary | §IV-A2 |
| Alignment-friendly bins (opt. #1) | split lines + ratio with 0/22/44/64 vs **0/8/32/64** | §IV-B1 |
| Design sweeps | 4 vs 8 line sizes, 4 vs 8 page sizes, LinePack vs LCP-style packing | §II-C, §IV-A1 |
| Uncompressed pages | fraction of pages stored at 4 KB = how many half-size metadata entries opt. #5 could use | §IV-B5 |
| Per-tag breakdown | all of the above split by weights / KV / activations (sidecar) | — |

### Stream of **writes** (LLC writebacks), Python simulator, needs new input

Replay a list of `(page, line, new 64 B data)` events against the page model:

| Feature | Why it needs a stream | Paper ref |
|---|---|---|
| Cache line overflow / underflow | a line only overflows if its *new* data compresses worse than its *old* data | §IV, Fig. 1c |
| Inflation room | where overflowed lines go; fills up over time | §III, Fig. 5a |
| **Page-overflow predictor** | counters update on overflows: local 2-bit per page, global 3-bit; fires at `local>=2 and global>=4` | §IV-B2, Fig. 5b |
| Predictor accuracy | true/false positives and negatives need to know what happened *afterwards* | §IV-B2 |
| Dynamic inflation room expansion | extra 512 B chunk when the inflation room is full | §IV-B3, Fig. 5c |
| Page overflow / relocation | page grows to the next size; count lines moved | §IV |
| Extra accesses from overflows | the "change in compressibility" part of the 63% → 15% | Fig. 4, Fig. 6 |
| Compression ratio over time | how much the optimizations give up between repacks | Fig. 7 |

Where the writes come from:
1. **Successive LLM dumps, diffed.** Changed lines = writebacks. No LLC filtering, and the order within an interval is unknown (replay in address order). Good enough to show the "zero then fill" pattern the predictor targets (KV cache, activations).
2. **gem5 LLC writeback trace.** Exactly what the paper uses; the same simulator takes it as input.

### Stream of **all** accesses (reads + writes), gem5 trace or gem5 itself

| Feature | Why | Paper ref |
|---|---|---|
| Metadata cache hit rate (96 KB, 8-way) | every read *and* write looks up its page's metadata | §III, §IV-B5 |
| Repacking trigger | repacking happens on metadata cache **eviction**, so it needs the cache simulated *(can be approximated in the writes-only simulator with an LRU over written pages)* | §IV-B4 |
| Local predictor counter lifetime | the counter lives in the metadata cache entry and is lost on eviction | §IV-B2 |
| Extra accesses from split lines on reads | needs how often each line is *read* | §IV-A2 |

### Not in Python, gem5 track

Timing, speedup, latency, energy (§VI–VII) and OS ballooning (§V, Fig. 8).

### Plan
1. **Static page model** (`src/compresso/page.py` + CLI): everything in the single-snapshot table.
2. **Write-replay simulator** with the predictor, taking a generic event list: everything in the stream-of-writes table, plus an approximate metadata cache.
3. Ask the LLM track for **several dumps of the same process over time**; switch to the gem5 trace when it's available.

---

## Big picture (Fig. 1, p. 2)

![Compresso Fig. 1: address spaces, page allocation, cache line overflow](img/compresso_fig1.png)

- **(a) Two translations.** VA → OSPA is the normal page table. OSPA → MPA (machine physical address) happens in the memory controller. Compresso is **OS-transparent**: the OS sees fixed 4 KB pages in OSPA, and only the memory controller knows pages are variable-sized in MPA.
- **(b) Page allocation.** A compressed page can be stored in variable-sized chunks (fragmentation) or built from fixed-size chunks (simple, but needs more pointers). **Compresso uses fixed 512 B chunks**, so a page is 512 B, 1 KB, 1.5 KB … 4 KB: 8 page sizes.
- **(c) Cache line overflow.** Lines are packed back to back (LinePack). If L1 grows on a writeback, every line after it has to move. Most of Compresso's design is about avoiding that data movement.

Caches hold uncompressed data. Only main memory is compressed (§II).

## Design choices (§II, pp. 2–3)

| Choice | Compresso | Why |
|---|---|---|
| Compressor | BPC, 64 B lines, with/without transform in parallel | See `bpc.md`. +13% memory saved vs plain BPC. |
| Line packing | **LinePack**: each line stores its size bin; a line's offset = sum of the sizes before it | LCP (one target size per page) loses 13% compression with BPC. |
| Line size bins | **4 bins: 0, 8, 32, 64 B** (2 bits per line) | See "Alignment-friendly line sizes" below. Already `BPCConfig.bins`. |
| Page allocation | **Incremental 512 B chunks**, up to 8 per page | 8 page sizes: 1.85× vs 1.59× for 4 sizes, but up to 53% more page resizing. Only worth it with the optimizations below. |
| Granularity | 4 KB OS pages; bigger pages are split into 4 KB pieces in MPA | Keeps the OS unchanged. |

## Metadata entry (Fig. 3, §III, pp. 3–4)

![Compresso Fig. 3: metadata entry organization](img/compresso_fig3.png)

One **64 B entry per OSPA page**, stored in a reserved MPA region (1.6% of memory). Address of the entry = `base + (ospa_page << 6)`.

| Field | Size | Contents |
|---|---|---|
| Control / free bytes | 2 B | page size (chunks), valid, zero, compressed flags, free space in the page (for repacking) |
| MPFNs | 32 B | up to 8 × 4 B machine frame numbers, one per 512 B chunk |
| Encoded line sizes | 16 B | 64 lines × 2 bits = the bin index of each line |
| Inflated line indices | 14 B | 17 × 6-bit line numbers stored in the inflation room + a 6-bit count (17·6 + 6 = 108 bits) |

- **valid:** the OSPA page is mapped in MPA. **zero:** the page is all zeros (needs no chunks). **compressed:** cleared when the page is stored uncompressed (4 KB, all lines 64 B).
- The entries are cached in a **metadata cache** in the memory controller. The page-overflow predictor's local counter lives in that cache entry (not in the 64 B entry in DRAM).

## Where the extra data movement comes from (§IV, pp. 4–5)

Compared to an uncompressed memory, a competitive LCP-style baseline makes **63% extra memory accesses** on average (max 180%). Three sources:

1. **Split-access lines.** A line that straddles a 64 B boundary in DRAM needs 2 reads (30.9% extra accesses with the 0/22/44/64 B bins of prior work).
2. **Overflows.** A writeback makes a line less compressible, so it no longer fits its slot. Cache line overflows happen ~4 per 1000 instructions. When enough lines grow, the **page overflows** into the next page size (~1 per million instructions) and may have to be relocated entirely.
3. **Metadata cache misses.** Every memory access needs the OSPA → MPA translation.

## The data-movement optimizations (§IV-B, pp. 5–6)

Applied in order, they bring extra accesses down: **63% → 36% → 26% → 19% → 15%**.

![Compresso Fig. 6: reduction in extra accesses per optimization](img/compresso_fig6.png)

| # | Optimization | Extra accesses after |
|---|---|---|
| 1 | Alignment-friendly line sizes | 63% → 36% |
| 2 | **Page-overflow prediction** | 36% → 26% |
| 3 | Dynamic inflation room expansion | 26% → 19% |
| 4 | Dynamic page repacking | (fixes lost compression, costs +1.8%) |
| 5 | Metadata cache optimization | 19% → 15% |

Final 15% = 3.2% split accesses + 2.1% compressibility changes + 9.7% metadata misses.

### Inflation room (Fig. 5a, p. 4)

![Compresso Fig. 5a: inflation room](img/compresso_fig5a.png)

- Free space at the end of the page's last chunk(s).
- When a writeback overflows a line's slot, the new line is stored **uncompressed (64 B)** in the inflation room instead of moving the rest of the page. Its old slot is left as is.
- The line number goes into one of the **17 inflation pointers** in the metadata, and the inflated-line count is incremented.
- It only works if the page still has 64 B free and a pointer is free.
- The figure also shows a split-access line (line 4 crosses a 64 B row).

### 1. Alignment-friendly line sizes (p. 5)

- Prior work picked bins 0/22/44/64 B to maximize compression, so 30.9% of lines are split across 64 B boundaries.
- Compresso re-ran the search to also keep lines aligned and got **0/8/32/64 B**. Compression drops only 0.25%, split lines drop to 3.2%.
- Already done in our code: `BPCConfig.bins = (0, 8, 32, 64)` and `binned_bytes()`.

### 2. Page-overflow predictor (Fig. 5b, p. 5)

![Compresso Fig. 5b: page-overflow predictor](img/compresso_fig5b.png)

**Problem.** Programs often zero a page and then write incompressible data into it. A zero page is maximally compressed, so every writeback overflows a line, the page grows through the page sizes one 512 B step at a time, and each step can relocate the whole page.

**Fix.** Detect this streaming pattern and jump the page straight to **4 KB uncompressed**. Repacking (optimization 4) recovers the compression later if the data turns out to be compressible after all.

Two saturating counters:

| Counter | Width | Where | `+1` when | `−1` when |
|---|---|---|---|---|
| Local | 2 bit (0–3) | one per **metadata cache entry**, i.e. per hot page | a writeback to this page causes a **cache line overflow** | a writeback causes a **cache line underflow** (new data is more compressible) |
| Global | 3 bit (0–7) | one for the whole system | a **page overflow** happens anywhere | a page underflow happens (per the figure) |

**Decision:** speculatively grow the page to 4 KB (uncompressed) when **both** MSBs are set, i.e. `local >= 2 and global >= 4`. In words: this page keeps receiving line overflows *and* the system as a whole is in a phase of page overflows.

Reading the state diagram:
- Local: `00 → 01 → 10 → 11` on line overflows, `11` saturates. Underflows walk back down. Red states (`10`, `11`) are "predict incompressible".
- Global: `000 … 111` on page overflows, page underflows walk back. Red states (`100`–`111`) are "incompressible phase".

Reported accuracy: **22.5% false negatives** (missed chances to save movement) and **19% false positives** (compression given up with no movement saved).

### 3. Dynamic inflation room expansion (Fig. 5c, p. 5)

![Compresso Fig. 5c: dynamic inflation room expansion](img/compresso_fig5c.png)

- Often a line overflows, pointers are free, but the page has no room left for another 64 B line.
- Option 1 (prior work): recompress the page. Up to 64 line reads + 64 writes.
- **Option 2 (Compresso):** allocate one more 512 B chunk and use it as inflation room. Costs 1 line write.
- Only possible while the page has **< 8 chunks** and **< 17 inflated lines**. Needs fixed-size chunk allocation.

### 4. Dynamic page repacking (p. 6)

- Optimizations 2 and 3 waste space on purpose. Without repacking, 24% of the compression is lost (Fig. 7).
- **Trigger:** the page's entry is **evicted from the metadata cache**. The pages that were made uncompressed are the hot, streamed ones, so they are in the cache and eviction means they've gone cold.
- **Condition:** repack only if it frees at least one 512 B chunk. The "free bytes" field in the metadata tracks this, so no data needs to be read to decide.
- Result: lost compression 24% → 2.6%, for 1.8% extra accesses.

### 5. Metadata cache optimization (p. 6)

- An uncompressed page has every line at 64 B, so it needs no line sizes and no inflation pointers. Only the first **32 B** of its entry (control + MPFNs) is cached.
- Two half-entries fit where one full entry would: up to double the effective cache size for incompressible pages.
- The metadata cache should be at least as large as the L2 TLB.
- Evaluation setup (§VI–VII): **96 KB, 8-way** metadata cache (1536 full 64 B entries), 2-cycle hit, 12-cycle (de)compression.

## Out of scope for now

§V (OS transparency: ballooning when memory runs out, Fig. 8) and §VI–VII (evaluation methodology, performance and energy). These don't change what the memory controller does with a line or a page.

## What this means for our implementation

Rough module split, building on `bpc.py`:

- **Page model.** A 4 KB page = 64 lines. For each line: bin index (0/8/32/64) from `binned_bytes`, its LinePack offset, whether it is inflated. For the page: chunks allocated (`ceil(bytes / 512)`, max 8), inflation room left, inflated count (max 17), zero/compressed flags.
- **Writeback handling**, the order we'll implement:
  1. Compress the new line, get its bin.
  2. Fits in its current slot → write in place. Smaller → line underflow (local counter −1).
  3. Bigger → line overflow (local counter +1). Then, if the predictor fires, make the page uncompressed 4 KB.
  4. Otherwise, if the inflation room has 64 B free and a pointer is free → inflate the line.
  5. Otherwise, if chunks < 8 and inflated < 17 → add a 512 B chunk as inflation room.
  6. Otherwise → page overflow: repack into the next page size (global counter +1), count the lines moved.
- **Predictor.** The local counters live in a metadata cache (96 KB, 8-way in the paper), plus one global counter. Eviction also triggers repacking.
- **Counters to report:** extra accesses split by source (split lines, overflow handling, metadata misses), line/page overflows, predictor TP/FP/FN, compression ratio over time.

### Static page model: what we implemented (#2, `src/compresso/page.py`)

`pack_page(sizes)` takes the 64 binned line sizes of one page, so any line compressor works. `PageConfig` holds the choices; `PageStats` sums pages into ratios. The CLI adds page columns to the summary (`data/README.md`). Choices where the paper is silent:
- **Uncompressed page.** A page whose packed bytes round up to 4 KB anyway is stored raw: compressed flag cleared, every line 64 B and aligned, no split accesses.
- **Zero page.** All lines zero → 0 B and the zero flag; the 64 B metadata is still counted in the "with metadata" ratio.
- **Split access.** A line touching more 64 B blocks than its size needs (for ≤ 64 B lines: crossing a 64 B boundary). 0 B lines never split. Reported as a share of all lines in the counted pages.
- **4 page sizes** = 512 B / 1 KB / 2 KB / 4 KB (the variable-sized-chunk comparison in §II-D).
- **LCP-packing** (Fig. 2): the target is the line size present in the page (or 64 B) that minimises `64 × target + exceptions × 64`; ties go to the larger target. Zero lines take a slot. Exceptions keep their slot and go raw after the slots. LCP's exception limit isn't modelled; a page that needs ≥ 4 KB is stored raw.
- **Grouping.** A page counts toward the sidecar region it starts in, like lines do. A trailing partial page is padded with zero lines.

Open questions (the paper doesn't say), with what the dynamic model (#6) does:
- **We need writes, not only snapshots.** The predictor and overflow logic run on a stream of LLC writebacks. A single memory dump only gives the compression ratio. Do we take successive dumps and diff them, or record a writeback trace? **Both:** `trace.build_trace_from_dumps` diffs dumps (changed lines in address order, cycle = dump index, no LLC filtering) into the #5 format, so gem5 traces drop in later.
- What exactly is a "page underflow" for the global counter? **A page shrinking to a smaller size** (overflow recompress or eviction repack): global −1.
- The order of the predictor check vs. the inflation room. **Predictor first**, since its purpose is to skip the slow path entirely.
- Does a page made uncompressed by the predictor reset its local counter? **No.** It is reset only when the page's metadata-cache entry is evicted (the counter lives there).
- How "false positive / false negative" are measured. **TP/FP:** a page the predictor made raw is settled when its entry is evicted (or at the end of the trace): TP if a later write to it would have overflowed that line's room in the old layout, FP otherwise. **FN:** a page overflow (recompress into a bigger size) while the predictor is on.
- The metadata cache replacement policy isn't stated. **LRU**, 96 KB / 8-way (1536 entries, set = page number mod 192). Only writebacks access it, since the traces have no reads.

### Dynamic model: what we implemented (#6, `src/compresso/dynamic.py`, `trace.py`)

The writeback order is the list above ("Writeback handling"); `dynamic.py`'s docstring has it in full. Each optimisation is a `DynamicConfig` switch, and `dynamic.fig6()` / `--fig6` replays one trace with them switched on one at a time (naive, +inflation room, +predictor, +expansion, +repacking). Further choices:
- **Naive baseline** (inflation room off): the overflowing line grows in place and every byte after it is read and written; if the page no longer fits it is recompressed into the next size.
- **Expansion counts as the page growing** for the global counter (+1), like a page overflow; it only avoids the data movement. Without this, expansion removes every page overflow and the predictor never fires. Expansion needs the inflation room on.
- **Recompress when the 17 pointers are full** even if the page has room; it counts as a recompression, and as a page overflow only if the page grows.
- **Inflated lines stay in the inflation room** when rewritten (64 B slot, never overflows). A smaller rewrite is an underflow; only repacking reclaims the space.
- **Costs** (extra 64 B accesses beyond the writeback): a split in-place write +1; a naive line move 2 × blocks after the line; a recompress / repack / raw conversion reads the old bytes and writes the new ones in whole 64 B blocks (raw = 64 writes); inflating and expanding cost 0 (the line write is the writeback itself). "Extra %" is per writeback, since the traces have no reads.
- **Repacking** happens only on eviction and only if `round_page(sum of current line sizes)` is smaller than the page (frees ≥ 1 chunk). A page made raw can repack back to compressed.
- **Pages never written** keep only their static size (the snapshot isn't held in memory). A writeback outside the snapshot starts from a zero page.
- **Ratio over time** = pages × 4 KB / allocated bytes (no metadata), sampled every `--sample-every` writebacks.
- Sequential streams (a KV cache filling in address order) gain nothing from the inflation room alone, because nothing sits after the growing line; the predictor and expansion are what help there. Random rewrites (`trace.random_rewrites`) show every step of Fig. 6.
