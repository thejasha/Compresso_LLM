"""SE-mode system with L1+L2 that runs a binary for writeback capture.

Requires the Compresso writeback hook in gem5 (sim/apply-writeback-hook.sh).
Set COMPRESSO_WB_FILE (and optionally COMPRESSO_SNAPSHOT_FILE) before launching.

Fast-forward (--ff-insts): run with writeback logging disabled until that many
committed instructions, then enable logging and continue for --maxinsts more.
Uses AtomicSimpleCPU + classic caches for speed (PinPoint distances are ~1e10
instr; TimingSimpleCPU cannot realistically FF that far).

Examples:
  gem5.opt configs/writeback_se.py workloads/rewrite_hot

  gem5.opt configs/writeback_se.py /path/to/mcf_base.x86_64_sse \\
    --cmd-args=inp.in --cwd=/path/to/mcf --mem-size=2GiB \\
    --ff-insts=17360000000 --maxinsts=10000000
"""

import os
import shlex
import sys
import time

import m5
from m5.objects import (
    AddrRange,
    AtomicSimpleCPU,
    DDR3_1600_8x8,
    L2XBar,
    MemCtrl,
    Process,
    Root,
    SEWorkload,
    SrcClockDomain,
    System,
    SystemXBar,
    VoltageDomain,
    X86TimingSimpleCPU,
)

GEM5_ROOT = os.environ.get("GEM5_ROOT", os.path.expanduser("~/gem5"))
m5.util.addToPath(os.path.join(GEM5_ROOT, "configs"))

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from caches import L1DCache, L1ICache, L2Cache  # noqa: E402
from common import SimpleOpts  # noqa: E402

this_dir = os.path.dirname(os.path.realpath(__file__))
default_binary = os.path.join(this_dir, "..", "workloads", "write_array")

SimpleOpts.add_option("binary", nargs="?", default=default_binary)
SimpleOpts.add_option("--cmd-args", default="", help="Extra argv after the binary")
SimpleOpts.add_option("--cwd", default="", help="Process working directory")
SimpleOpts.add_option(
    "--mem-size",
    default="32MiB",
    help="Physical memory map size (snapshot dumps this whole range if enabled)",
)
SimpleOpts.add_option(
    "--maxinsts",
    default="0",
    help="Instructions to capture after fast-forward (0 = until exit)",
)
SimpleOpts.add_option(
    "--ff-insts",
    default="0",
    help="Skip this many instructions before enabling writeback capture",
)
SimpleOpts.add_option(
    "--cpu-mode",
    default="auto",
    help="auto|atomic|timing — auto uses atomic when ff-insts>0 else timing",
)
args = SimpleOpts.parse_args()

ff_insts = int(args.ff_insts)
maxinsts = int(args.maxinsts)
cpu_mode = args.cpu_mode
if cpu_mode == "auto":
    cpu_mode = "atomic" if ff_insts > 0 else "timing"

system = System()
system.clk_domain = SrcClockDomain()
system.clk_domain.clock = "1GHz"
system.clk_domain.voltage_domain = VoltageDomain()
system.mem_mode = "atomic" if cpu_mode == "atomic" else "timing"
system.mem_ranges = [AddrRange(args.mem_size)]

system.membus = SystemXBar()
system.mem_ctrl = MemCtrl()
system.mem_ctrl.dram = DDR3_1600_8x8()
system.mem_ctrl.dram.range = system.mem_ranges[0]
system.mem_ctrl.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports

binary = os.path.abspath(args.binary)
extra = shlex.split(args.cmd_args) if args.cmd_args else []
cwd = args.cwd if args.cwd else os.path.dirname(binary)

system.workload = SEWorkload.init_compatible(binary)
process = Process()
process.cmd = [binary] + extra
process.cwd = cwd

if cpu_mode == "atomic":
    system.cpu = AtomicSimpleCPU(cpu_id=0)
else:
    system.cpu = X86TimingSimpleCPU(cpu_id=0)

system.cpu.icache = L1ICache(args)
system.cpu.dcache = L1DCache(args)
system.cpu.icache.connectCPU(system.cpu)
system.cpu.dcache.connectCPU(system.cpu)
system.l2bus = L2XBar()
system.cpu.icache.connectBus(system.l2bus)
system.cpu.dcache.connectBus(system.l2bus)
system.l2cache = L2Cache(args)
system.l2cache.connectCPUSideBus(system.l2bus)
system.l2cache.connectMemSideBus(system.membus)

system.cpu.createInterruptController()
system.cpu.interrupts[0].pio = system.membus.mem_side_ports
system.cpu.interrupts[0].int_requestor = system.membus.cpu_side_ports
system.cpu.interrupts[0].int_responder = system.membus.mem_side_ports

system.cpu.workload = process
system.cpu.createThreads()

wb_path = os.environ.get("COMPRESSO_WB_FILE")
snap_path = os.environ.get("COMPRESSO_SNAPSHOT_FILE")

# Phase plan: optional silent FF, then capture window.
if ff_insts > 0:
    system.cpu.max_insts_any_thread = ff_insts
    if "COMPRESSO_WB_FILE" in os.environ:
        del os.environ["COMPRESSO_WB_FILE"]
    if "COMPRESSO_SNAPSHOT_FILE" in os.environ:
        del os.environ["COMPRESSO_SNAPSHOT_FILE"]
elif maxinsts > 0:
    system.cpu.max_insts_any_thread = maxinsts

root = Root(full_system=False, system=system)
m5.instantiate()

print(
    f"Beginning simulation! binary={binary} cwd={cwd} mem={args.mem_size} "
    f"cpu_mode={cpu_mode} cmd={process.cmd} ff_insts={ff_insts} "
    f"maxinsts={maxinsts}"
)

if ff_insts > 0:
    t0 = time.time()
    print(f"Fast-forward (no writeback log) for {ff_insts} instructions...")
    exit_event = m5.simulate()
    ff_s = time.time() - t0
    rate = ff_insts / ff_s if ff_s > 0 else 0
    print(
        f"FF done @ tick {m5.curTick()} ({exit_event.getCause()}) "
        f"wall={ff_s:.1f}s (~{rate:,.0f} inst/s)"
    )
    if maxinsts <= 0:
        print("No --maxinsts capture window requested; exiting after FF.")
    else:
        if wb_path:
            os.environ["COMPRESSO_WB_FILE"] = wb_path
        if snap_path:
            os.environ["COMPRESSO_SNAPSHOT_FILE"] = snap_path
        # Schedule relative stop: next `maxinsts` committed instructions.
        system.cpu.scheduleInstStopAnyThread(maxinsts)
        print(
            f"Capture window: next {maxinsts} instructions "
            f"(absolute ~{ff_insts} .. {ff_insts + maxinsts})"
        )
        t1 = time.time()
        exit_event = m5.simulate()
        det_s = time.time() - t1
        print(
            f"Exiting @ tick {m5.curTick()} because {exit_event.getCause()} "
            f"(capture wall={det_s:.1f}s)"
        )
else:
    exit_event = m5.simulate()
    print(f"Exiting @ tick {m5.curTick()} because {exit_event.getCause()}")
