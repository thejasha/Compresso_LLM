#!/usr/bin/env bash
# Fetch + build the benchmarks and inputs used by scripts/collect_bench_dumps.py (#7).
# Everything goes under data/ (gitignored). Safe to re-run: skips what exists.
set -euo pipefail
cd "$(dirname "$0")/../.."
SRC=data/bench-src IN=data/bench-inputs
mkdir -p "$SRC" "$IN"

# Graph500 2.1.4: last release with a sequential (no-MPI) reference, seq-csr.
if [ ! -x "$SRC/graph500/seq-csr/seq-csr" ]; then
  [ -d "$SRC/graph500" ] || git clone -q --depth 1 --branch graph500-2.1.4 \
    https://github.com/graph500/graph500.git "$SRC/graph500"
  # Plain malloc (no USE_MMAP_LARGE), no OpenMP: one process, private heap.
  printf 'CFLAGS = -O2 -std=gnu99\nLDLIBS = -lm -lrt\nCPPFLAGS =\nBUILD_OPENMP = No\n' \
    > "$SRC/graph500/make.inc"
  make -C "$SRC/graph500" seq-csr/seq-csr
fi

# SNAP: Forestfire and centrality (= the paper's "Pagerank (centrality)", ref [25]).
[ -d "$SRC/snap" ] || git clone -q --depth 1 https://github.com/snap-stanford/snap.git "$SRC/snap"
for ex in forestfire centrality; do
  [ -x "$SRC/snap/examples/$ex/$ex" ] || make -C "$SRC/snap/examples/$ex"
done

# Inputs
FF="$SRC/snap/examples/forestfire/forestfire"
[ -s "$IN/ff1m.txt" ]   || "$FF" -o:"$IN/ff1m.txt" -n:1000000 >/dev/null
[ -s "$IN/ff20000.txt" ] || "$FF" -o:"$IN/ff20000.txt" -n:20000 >/dev/null
[ -s "$IN/ff_head.txt" ] || head -3000000 "$IN/ff1m.txt" > "$IN/ff_head.txt"
[ -s "$IN/ff1m_x4.txt" ] || cat "$IN"/ff1m.txt "$IN"/ff1m.txt "$IN"/ff1m.txt "$IN"/ff1m.txt > "$IN/ff1m_x4.txt"
[ -s "$IN/clip720.y4m" ] || ffmpeg -loglevel error -y \
  -f lavfi -i testsrc2=size=1280x720:rate=30 -f lavfi -i mandelbrot=size=1280x720:rate=30 \
  -filter_complex "[0][1]blend=all_mode=average" -t 10 -pix_fmt yuv420p "$IN/clip720.y4m"
echo "benchmarks built; inputs in $IN"
