"""Dump benchmark memory at retired-instruction counts, then compress each dump (#7).

collect_bench_dumps.py pauses at wall-clock seconds. The Compresso paper (§VI)
samples by instruction count instead: 10 CompressPoints of 200M instructions,
plus a dump every 200M instructions for its ratio-over-the-run curve. This
script does the same:

  --points count        run each benchmark to the end, record its total
                        retired user instructions (results/insn/counts.json)
  --points pinpoints    dump at the SimPoint offsets shipped with the
                        university SPEC package (data/spec2006/pinpoints_64/
                        NAME.pp, weights in NAME.wt)
  --points uniform:K    dump at K evenly spaced points: (i + 0.5) / K of the
                        total from `count`

Instructions are counted with perf_event_open (user space only, so
perf_event_paranoid=2 is enough), one counter per hybrid PMU (cpu_core +
cpu_atom) summed, enabled at exec. The process is stopped with SIGSTOP when
the count passes the target; the overshoot (a few million instructions) is
recorded.

Each dump is compressed right away with the static model of
validate_vs_paper.py (64-bit BPC words) and deleted, so the disk never holds
more than a few dumps (unless --keep DIR). Per-dump metrics: results/insn/<mode>/NAME.pK.json.

Usage:
  python scripts/collect_insn_dumps.py --points count
  python scripts/collect_insn_dumps.py --points pinpoints
  python scripts/collect_insn_dumps.py --points uniform:10
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_vs_paper as vp
from collect_bench_dumps import dump_process

ROOT = Path(__file__).resolve().parent.parent
PINPOINTS = ROOT / "data/spec2006/pinpoints_64"
OUT = ROOT / "results/insn"
NON_SPEC = ("graph500", "forestfire", "pagerank")  # the 3 non-SPEC Fig. 2 benchmarks

# --- perf_event_open -------------------------------------------------------
_libc = ctypes.CDLL(None, use_errno=True)
SYS_perf_event_open = 298  # x86-64
PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS = 0, 1
F_DISABLED, F_INHERIT, F_EXCLUDE_KERNEL, F_EXCLUDE_HV, F_ENABLE_ON_EXEC = 1, 2, 1 << 5, 1 << 6, 1 << 12


def _pmu_types() -> list[int]:
    out = []
    for name in ("cpu_core", "cpu_atom"):
        f = Path(f"/sys/bus/event_source/devices/{name}/type")
        if f.is_file():
            out.append(int(f.read_text()))
    return out


def open_counters(pid: int) -> list[int]:
    fds = []
    for ext in _pmu_types() or [0]:
        attr = bytearray(128)
        flags = F_DISABLED | F_INHERIT | F_EXCLUDE_KERNEL | F_EXCLUDE_HV | F_ENABLE_ON_EXEC
        struct.pack_into("<IIQQQQQ", attr, 0, PERF_TYPE_HARDWARE, 128,
                         (ext << 32) | PERF_COUNT_HW_INSTRUCTIONS, 0, 0, 0, flags)  # fmt: skip
        buf = (ctypes.c_char * 128).from_buffer(attr)
        fd = _libc.syscall(SYS_perf_event_open, buf, pid, -1, -1, 0)
        if fd < 0:
            e = ctypes.get_errno()
            raise OSError(e, f"perf_event_open: {os.strerror(e)}")
        fds.append(fd)
    return fds


def read_count(fds: list[int]) -> int:
    return sum(struct.unpack("<Q", os.read(fd, 8))[0] for fd in fds)


# --- benchmarks --------------------------------------------------------------
def load_specs() -> list[dict]:
    specs = [s for s in json.loads((ROOT / "scripts/bench/benchmarks.json").read_text())["benchmarks"]
             if s["name"] in NON_SPEC]  # fmt: skip
    specs += json.loads((ROOT / "scripts/bench/spec2006.json").read_text())["benchmarks"]
    return specs


def pinpoints(name: str) -> list[tuple[int, float]]:
    base = name.removeprefix("spec-")
    pp, wt = PINPOINTS / f"{base}.pp", PINPOINTS / f"{base}.wt"
    if not pp.is_file():
        return []
    offs = [int(x) for x in pp.read_text().split()]
    wts = [float(x) for x in wt.read_text().split()] if wt.is_file() else [1.0] * len(offs)
    return sorted(zip(offs, wts))


def stopped(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] in "Tt"
    except FileNotFoundError:
        return True


def run_one(spec: dict, targets: list[tuple[int, float]], tmp: Path, done_q: queue.Queue,
            min_free_gb: float, log) -> dict:
    """Run spec to the end, stopping at each target instruction count to dump."""
    name = spec["name"]
    cwd = (ROOT / spec.get("cwd", ".")).resolve()
    cmd = spec["cmd"] if isinstance(spec["cmd"], list) else shlex.split(spec["cmd"])
    env = {**os.environ, "OMP_NUM_THREADS": "1"}  # one thread: inherited counters sum only at exit
    # The shell stops itself before exec'ing the benchmark, so the counter is attached
    # first; enable_on_exec then starts counting at the exec.
    with open(tmp / f"{name}.log", "wb") as logf:
        proc = subprocess.Popen(["sh", "-c", 'kill -STOP $$; exec "$@"', "sh", *cmd],
                                cwd=cwd, env=env, stdout=logf, stderr=subprocess.STDOUT)  # fmt: skip
    pid = proc.pid
    while not stopped(pid):
        time.sleep(0.001)
    fds = open_counters(pid)
    t0 = time.monotonic()
    os.kill(pid, signal.SIGCONT)
    status, last = None, 0
    todo = list(enumerate(targets))
    try:
        while True:
            if proc.poll() is not None:
                status = proc.returncode
                break
            last = read_count(fds)
            if todo and last >= todo[0][1][0]:
                i, (target, w) = todo.pop(0)
                os.kill(pid, signal.SIGSTOP)
                while not stopped(pid):
                    time.sleep(0.001)
                at = read_count(fds)
                while shutil.disk_usage(tmp).free < min_free_gb * 2**30:
                    time.sleep(5)  # let the compressor catch up
                out_bin = tmp / f"{name}.p{i}.bin"
                meta = {"benchmark": name, "cmd": cmd, "dump_index": i, "target_insn": target,
                        "insn": at, "weight": w, "wall_s": round(time.monotonic() - t0, 2)}  # fmt: skip
                sc = dump_process(pid, out_bin, meta)
                os.kill(pid, signal.SIGCONT)
                log(f"[{name}] p{i} @ {at / 1e9:.1f} G insn (target {target / 1e9:.1f} G, "
                    f"{meta['wall_s']} s): {sc['resident_pages'] * 4 / 1024:.0f} MiB")  # fmt: skip
                done_q.put(out_bin)
                continue
            gap = (todo[0][1][0] - last) if todo else 10**12
            time.sleep(0.002 if gap < 5e9 else min(0.5, gap / 3e10))
        total = read_count(fds)  # inherited children are folded in at exit
    finally:
        if status is None:
            proc.kill()
            proc.wait()
        for fd in fds:
            os.close(fd)
    rc = status
    missed = [t for _, (t, _) in todo]
    log(f"[{name}] exit rc={rc} after {total / 1e9:.1f} G insn, {time.monotonic() - t0:.0f} s"
        + (f"; ended before {len(missed)} target(s): {[round(m / 1e9) for m in missed]} G" if missed else ""))
    return {"name": name, "rc": rc, "insn": total, "wall_s": round(time.monotonic() - t0, 1),
            "missed_targets": missed}  # fmt: skip


def compressor(q: queue.Queue, out: Path, jobs: int, log, keep: Path | None = None) -> None:
    with ProcessPoolExecutor(jobs, initializer=vp._init_worker, initargs=(64,)) as pool:
        while (path := q.get()) is not None:
            t = time.monotonic()
            m = vp.metrics(vp.run_dump(path, pool, 1024))
            sc = json.loads(path.with_suffix(".json").read_text())
            rec = {k: sc[k] for k in ("benchmark", "dump_index", "target_insn", "insn", "weight", "wall_s")}
            rec.update({k: v for k, v in m.items() if k != "hist"})
            (out / f"{path.stem}.json").write_text(json.dumps(rec, indent=1) + "\n")
            for suf in (".bin", ".pages", ".json"):
                if keep is None:
                    path.with_suffix(suf).unlink(missing_ok=True)
                else:  # NAME.pK -> NAME.tK, the names build_dump_traces.py reads
                    name, k = path.stem.rsplit(".p", 1)
                    shutil.move(path.with_suffix(suf), keep / f"{name}.t{k}{suf}")
            log(f"  compressed {path.stem}: {m['mib']:.0f} MiB, line {m['line_ratio']:.2f}, "
                f"LCP {m['lcp_line_ratio']:.2f}, zero {m['zero_page_pct']:.0f}% "
                f"({time.monotonic() - t:.0f} s, {q.qsize()} queued)")  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--points", required=True, help="count | pinpoints | uniform:K")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--parallel", type=int, default=8, help="benchmarks running at once")
    ap.add_argument("--jobs", type=int, default=12, help="compression worker processes")
    ap.add_argument("--tmp", default=str(ROOT / "data/bench-insn"))
    ap.add_argument("--min-free-gb", type=float, default=40)
    ap.add_argument("--keep", metavar="DIR", help="keep the dumps in DIR as NAME.tK.{bin,pages,json} "
                    "(for scripts/bench/build_dump_traces.py --dumps DIR) instead of deleting them")
    args = ap.parse_args(argv)

    specs = load_specs()
    if args.only:
        specs = [s for s in specs if s["name"] in args.only]
    mode = args.points.replace(":", "")
    counts_f = OUT / "counts.json"
    counts = json.loads(counts_f.read_text()) if counts_f.is_file() else {}
    plan: dict[str, list[tuple[int, float]]] = {}
    for s in specs:
        n = s["name"]
        if args.points == "count":
            plan[n] = []
        elif args.points == "pinpoints":
            if pp := pinpoints(n):
                plan[n] = pp
        elif args.points.startswith("uniform:"):
            k = int(args.points.split(":")[1])
            if n not in counts:
                print(f"skip {n}: no instruction count, run --points count first", file=sys.stderr)
                continue
            plan[n] = [(int((i + 0.5) / k * counts[n]["insn"]), 1.0) for i in range(k)]
        else:
            ap.error(f"bad --points {args.points}")
    tmp, out = Path(args.tmp), OUT / mode
    tmp.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    t_start = time.monotonic()

    def log(msg: str) -> None:
        with lock:
            print(f"{(time.monotonic() - t_start) / 60:6.1f} min  {msg}", file=sys.stderr, flush=True)

    log(f"{mode}: {len(plan)} benchmarks, {sum(map(len, plan.values()))} dumps")
    q: queue.Queue = queue.Queue()
    keep = Path(args.keep) if args.keep else None
    if keep:
        keep.mkdir(parents=True, exist_ok=True)
    comp = threading.Thread(target=compressor, args=(q, out, args.jobs, log, keep))
    comp.start()
    todo = sorted(plan, key=lambda n: -counts.get(n, {}).get("insn", 0))  # longest first
    results = {}
    sem = threading.Semaphore(args.parallel)

    def worker(n: str) -> None:
        with sem:
            spec = next(s for s in specs if s["name"] == n)
            try:
                results[n] = run_one(spec, plan[n], tmp, q, args.min_free_gb, log)
            except Exception as e:  # noqa: BLE001 - keep the other benchmarks going
                log(f"[{n}] FAILED: {e!r}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in todo]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    q.put(None)
    comp.join()
    if args.points == "count":
        counts.update(results)
        counts_f.write_text(json.dumps(counts, indent=1) + "\n")
    (out / "runs.json").write_text(json.dumps(results, indent=1) + "\n")
    log(f"done: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
