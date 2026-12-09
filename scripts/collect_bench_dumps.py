"""Collect memory dumps of benchmark programs for validation against the paper (#7).

Runs each benchmark as a child process, pauses it (SIGSTOP) at given times,
and copies every *resident* page of its private writable mappings (heap,
stack, anonymous mmaps, .data/.bss) into NAME.bin, with a NAME.json sidecar in
the format of data/README.md. One region per mapping. NAME.pages lists the
virtual address of every dumped 4 KB page (little-endian u64, in .bin order),
so dumps of the same process taken at different times can be lined up by
address to make writeback traces (#6, scripts/bench/build_dump_traces.py).

Only resident pages are dumped (from /proc/PID/pagemap): reserved but never
touched memory isn't stored by any real memory and would inflate the ratio
with free zero pages. The sidecar records how much was skipped.

Reading another process's memory needs ptrace rights; with the default
kernel.yama.ptrace_scope=1 a parent may read its children, which is why this
script launches the benchmarks itself. If a benchmark forks (e.g. the gcc
driver runs cc1), the process with the largest RSS in the tree is dumped.

Usage:
  python scripts/collect_bench_dumps.py [--only NAME ...] [--list]

Benchmarks are defined in scripts/bench/benchmarks.json; build their inputs
with scripts/bench/build.sh first.
"""

from __future__ import annotations

import argparse
import array
import json
import os
import shlex
import signal
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = os.sysconf("SC_PAGE_SIZE")
SKIP_PATHS = ("[vvar]", "[vdso]", "[vsyscall]", "[vvar_vclock]")


@dataclass
class Mapping:
    start: int
    end: int
    perms: str
    path: str

    @property
    def tag(self) -> str:
        name = self.path or "anon"
        return f"{name}@{self.start:x}"


def read_maps(pid: int) -> list[Mapping]:
    maps = []
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            parts = line.split(maxsplit=5)
            lo, hi = (int(x, 16) for x in parts[0].split("-"))
            path = parts[5].strip() if len(parts) > 5 else ""
            maps.append(Mapping(lo, hi, parts[1], path))
    return maps


def wanted(m: Mapping) -> bool:
    """Private writable memory: what the program's data lives in."""
    return m.perms.startswith("rw") and m.perms[3] == "p" and m.path not in SKIP_PATHS


def resident_pages(pagemap, m: Mapping) -> list[int]:
    """Page addresses in m that are present in RAM or swapped out."""
    n = (m.end - m.start) // PAGE
    pagemap.seek((m.start // PAGE) * 8)
    raw = pagemap.read(n * 8)
    out = []
    for i, (entry,) in enumerate(struct.iter_unpack("<Q", raw)):
        if entry & (3 << 62):  # bit 63 present, bit 62 swapped
            out.append(m.start + i * PAGE)
    return out


def tree(pid: int) -> list[int]:
    """pid and all its descendants."""
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        try:
            for tid in os.listdir(f"/proc/{p}/task"):
                with open(f"/proc/{p}/task/{tid}/children") as f:
                    todo.extend(int(c) for c in f.read().split())
        except FileNotFoundError:
            pass
    return out


def rss(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/statm") as f:
            return int(f.read().split()[1])
    except (FileNotFoundError, ProcessLookupError):
        return -1


def signal_tree(pids: list[int], sig: int) -> None:
    for p in pids:
        try:
            os.kill(p, sig)
        except ProcessLookupError:
            pass


def dump_process(pid: int, out_bin: Path, meta: dict) -> dict:
    """Copy the resident private writable pages of pid. Process must be stopped."""
    regions = []
    page_addrs = array.array("Q")  # virtual address of each dumped page, in .bin order
    mapped = resident = unreadable = 0
    offset = 0
    with (
        open(f"/proc/{pid}/pagemap", "rb") as pagemap,
        open(f"/proc/{pid}/mem", "rb", buffering=0) as mem,
        open(out_bin, "wb") as out,
    ):
        for m in filter(wanted, read_maps(pid)):
            mapped += (m.end - m.start) // PAGE
            length = 0
            for addr in resident_pages(pagemap, m):
                try:
                    mem.seek(addr)
                    data = mem.read(PAGE)
                except OSError:
                    data = b""
                if len(data) != PAGE:
                    unreadable += 1
                    continue
                out.write(data)
                page_addrs.append(addr)
                length += PAGE
            resident += length // PAGE
            if length:
                kind = "other"
                regions.append(
                    {"offset": offset, "length": length, "tag": m.tag,
                     "dtype": "unknown", "kind": kind}
                )  # fmt: skip
                offset += length
    sidecar = {
        "source": "scripts/collect_bench_dumps.py (resident private writable pages)",
        "model": meta["benchmark"],
        **meta,
        "dumped_pid_comm": Path(f"/proc/{pid}/comm").read_text().strip(),
        "page_bytes": PAGE,
        "mapped_pages": mapped,
        "resident_pages": resident,
        "unreadable_pages": unreadable,
        "regions": regions,
    }
    out_bin.with_suffix(".json").write_text(json.dumps(sidecar, indent=1) + "\n")
    if sys.byteorder != "little":
        page_addrs.byteswap()
    out_bin.with_suffix(".pages").write_bytes(page_addrs.tobytes())
    return sidecar


def run_benchmark(spec: dict, out_dir: Path) -> list[Path]:
    name = spec["name"]
    cwd = (ROOT / spec.get("cwd", ".")).resolve()
    cmd = spec["cmd"] if isinstance(spec["cmd"], list) else shlex.split(spec["cmd"])
    times = sorted(spec["dump_at_s"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stdout = open(out_dir / f"{name}.log", "w")  # noqa: SIM115 - closed in finally
    print(f"[{name}] {' '.join(cmd)}  (dumps at {times} s)", file=sys.stderr)
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=stdout, stderr=subprocess.STDOUT)
    t0 = time.monotonic()
    written = []
    try:
        for i, t in enumerate(times):
            while time.monotonic() - t0 < t and proc.poll() is None:
                time.sleep(0.02)
            if proc.poll() is not None:
                print(f"[{name}] exited (rc={proc.returncode}) before the {t} s dump; "
                      "lower dump_at_s or make the input bigger", file=sys.stderr)  # fmt: skip
                break
            pids = tree(proc.pid)
            signal_tree(pids, signal.SIGSTOP)
            time.sleep(0.05)  # let every thread stop
            target = max(pids, key=rss)
            out_bin = out_dir / f"{name}.t{i}.bin"
            meta = {
                "benchmark": name,
                "cmd": cmd,
                "dump_index": i,
                "dump_at_s": round(time.monotonic() - t0, 3),
                "note": spec.get("note", ""),
            }
            sc = dump_process(target, out_bin, meta)
            signal_tree(pids, signal.SIGCONT)
            mb = sc["resident_pages"] * PAGE / 2**20
            print(f"[{name}] t{i} @ {meta['dump_at_s']} s: {mb:.1f} MiB resident "
                  f"of {sc['mapped_pages'] * PAGE / 2**20:.1f} MiB mapped "
                  f"({sc['dumped_pid_comm']}) -> {out_bin}", file=sys.stderr)  # fmt: skip
            written.append(out_bin)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        stdout.close()
    return written


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--config", default=str(ROOT / "scripts/bench/benchmarks.json"))
    p.add_argument("--out", default=str(ROOT / "data/bench"))
    p.add_argument("--only", nargs="*", help="benchmark names to run (default: all)")
    p.add_argument("--list", action="store_true", help="list benchmarks and exit")
    args = p.parse_args(argv)

    specs = json.loads(Path(args.config).read_text())["benchmarks"]
    if args.list:
        for s in specs:
            print(f"{s['name']:14} paper: {s.get('paper', '-'):12} {s.get('note', '')}")
        return 0
    if args.only:
        unknown = set(args.only) - {s["name"] for s in specs}
        if unknown:
            p.error(f"unknown benchmark(s): {sorted(unknown)}")
        specs = [s for s in specs if s["name"] in args.only]
    for s in specs:
        run_benchmark(s, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
