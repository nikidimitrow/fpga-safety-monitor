#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the test benches and run them: the fault injection on the bare monitor, a short test
of the version for the board, and the test bench for another board. SIM=verilator or icarus;
name a top level to run only that one."""
import os
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RTL = [ROOT / "rtl" / f for f in ("uart_rx.sv", "frame_check.sv", "envelope.sv", "safety_core.sv",
                                  "safety_monitor.sv")]
BENCHES = {                                     # top level: its sources, its tests, parameters
    "tb_top": ([HERE / "heartbeat_only.sv", HERE / "tb_top.sv"], "test_faults", {}),
    "evb_top": ([ROOT / "board" / "report.sv", ROOT / "board" / "evb_top.sv"], "test_board", {}),
    "bench_top": ([ROOT / "bench" / f for f in ("power_bench.sv", "bench_report.sv", "bench_top.sv")],
                  "test_bench", {"OFF_MS": 50}),    # 500 in the bitstream and in the proof
}

sim = os.environ.get("SIM", "verilator")
args, plusargs = ["-g2012"], []
if sim == "verilator":                          # registers start with random values
    args = ["--timing", "-O3", "-Wno-fatal", "--x-initial", "unique"]
    plusargs = ["+verilator+rand+reset+2", "+verilator+seed+1"]
failed = 0
for top, (sources, tests, parameters) in BENCHES.items():
    if len(sys.argv) > 1 and top not in sys.argv[1:]:
        continue
    runner = get_runner(sim)
    build = ROOT / "build" / sim / top
    runner.build(sources=RTL + sources, hdl_toplevel=top, build_args=args, build_dir=build,
                 parameters=parameters, timescale=("1ns", "1ns"), always=True)
    xml = runner.test(hdl_toplevel=top, test_module=tests, test_dir=HERE, build_dir=build,
                      plusargs=plusargs, results_xml=str(build / "results.xml"))
    failed += xml.read_text().count("<failure")
sys.exit(1 if failed else 0)
