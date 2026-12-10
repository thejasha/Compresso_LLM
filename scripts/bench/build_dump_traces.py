"""Build writeback traces from successive benchmark dumps, lined up by address (#6).

collect_bench_dumps.py dumps only resident pages, packed back to back, so byte
offset X of NAME.t0.bin and NAME.t1.bin are usually different addresses. Each
dump has a NAME.tN.pages list of page virtual addresses; this script uses it:

- Every virtual page seen in any dump gets a slot (pages in address order).
  Slot i is "physical" address i * 4096 in the trace.
- snapshot.bin = each page's contents in the first dump that has it. A page
  that first shows up in a later dump counts as allocated with that data, not
  as a zero page filled line by line (that made every new page look perfectly
  compressible at the start and then overflow on every write).
- For each later dump k, every 64 B line of a page that was already in an
  earlier dump, and whose contents differ from the last dump that had it, is a
  writeback with cycle k, in slot order. Pages missing from dump k (freed or
  swapped) produce no writebacks.

What these traces can't show (dump diffs, not a simulator): the real order of
writes inside an interval, lines written more than once between dumps, LLC
filtering, and reads. See #5 for simulator traces.

Usage:
  python scripts/bench/build_dump_traces.py [NAME ...]   (default: every NAME with t0..t2)
Writes data/traces/NAME/ (gitignored).
"""

from __future__ import annotations

import argparse
import array
import json
import mmap
import sys
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from compresso import trace

PAGE = 4096
LINE = 64


def _pages(path: Path) -> array.array:
    a = array.array("Q")
    a.frombytes(path.read_bytes())
    if sys.byteorder != "little":
        a.byteswap()
    return a


def build(name: str, dumps_dir: Path, out_root: Path) -> Path:
    bins = sorted(dumps_dir.glob(f"{name}.t[0-9].bin"))
    if len(bins) < 2:
        raise ValueError(f"{name}: need at least 2 dumps, found {len(bins)}")
    maps = []  # per dump: virtual page address -> page index in its .bin
    for b in bins:
        pages_file = b.with_suffix(".pages")
        if not pages_file.is_file():
            raise ValueError(f"{pages_file} missing: re-collect with the current dumper")
        vas = _pages(pages_file)
        if len(vas) * PAGE != b.stat().st_size:
            raise ValueError(f"{b}: {len(vas)} page addresses for {b.stat().st_size} B")
        maps.append({va: i for i, va in enumerate(vas)})
    slots = sorted(set().union(*maps))
    out = out_root / name
    out.mkdir(parents=True, exist_ok=True)

    with ExitStack() as st:
        mms = []
        for b in bins:
            f = st.enter_context(open(b, "rb"))
            mms.append(st.enter_context(mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)))

        def page_of(k: int, va: int) -> bytes | None:
            i = maps[k].get(va)
            return None if i is None else mms[k][i * PAGE : (i + 1) * PAGE]

        def first(va: int) -> bytes:
            return next(p for k in range(len(bins)) if (p := page_of(k, va)) is not None)

        with open(out / "snapshot.bin", "wb") as snap:
            snap.writelines(first(va) for va in slots)

        def writebacks():
            for k in range(1, len(bins)):
                for slot, va in enumerate(slots):
                    new = page_of(k, va)
                    if new is None:
                        continue
                    old = next((p for j in range(k - 1, -1, -1)
                                if (p := page_of(j, va)) is not None), None)  # fmt: skip
                    if old is None or new == old:  # first appearance: in the snapshot
                        continue
                    for off in range(0, PAGE, LINE):
                        if new[off : off + LINE] != old[off : off + LINE]:
                            yield trace.Writeback(k, slot * PAGE + off, new[off : off + LINE])

        n = trace.write_writebacks(out / "writebacks.bin", writebacks())

    info = {
        "source": "scripts/bench/build_dump_traces.py: diffs of successive dumps by virtual address",
        "benchmark": name,
        "dumps": [str(b.relative_to(ROOT) if b.is_relative_to(ROOT) else b) for b in bins],
        "pages": len(slots),
        "pages_per_dump": [len(m) for m in maps],
        "writebacks": n,
        "snapshot": "each page's first appearance (pages appearing later count as allocated)",
        "cycle": "dump index (1 = t0 -> t1, 2 = t1 -> t2); order inside an interval = address order",
    }
    (out / "trace.json").write_text(json.dumps(info, indent=2) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("names", nargs="*", help="benchmark names (default: all with dumps)")
    ap.add_argument("--dumps", default=str(ROOT / "data/bench"))
    ap.add_argument("--out", default=str(ROOT / "data/traces"))
    args = ap.parse_args(argv)
    dumps = Path(args.dumps)
    names = args.names or sorted({p.name.split(".t")[0] for p in dumps.glob("*.t1.pages")})
    for name in names:
        try:
            d = build(name, dumps, Path(args.out))
        except ValueError as e:
            print(f"build_dump_traces: {e}", file=sys.stderr)
            continue
        info = json.loads((d / "trace.json").read_text())
        print(f"{name:26} {info['pages']:8} pages  {info['writebacks']:10} writebacks -> {d}",
              file=sys.stderr)  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
