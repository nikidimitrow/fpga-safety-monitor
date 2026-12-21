#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the test bench and run the fault injection tests. SIM=verilator or icarus."""
import os
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
RTL = HERE.parent / "rtl"
SOURCES = [RTL / f for f in ("uart_rx.sv", "frame_check.sv", "envelope.sv", "safety_core.sv",
                             "safety_monitor.sv")] + [HERE / "heartbeat_only.sv", HERE / "tb_top.sv"]

sim = os.environ.get("SIM", "verilator")
runner = get_runner(sim)
args = ["--timing", "-O3", "-Wno-fatal"] if sim == "verilator" else ["-g2012"]
build = HERE.parent / "build" / sim
runner.build(sources=SOURCES, hdl_toplevel="tb_top", build_args=args, build_dir=build,
             timescale=("1ns", "1ns"), always=True)
xml = runner.test(hdl_toplevel="tb_top", test_module="test_faults", test_dir=HERE,
                  build_dir=build, results_xml=str(build / "results.xml"))
failed = xml.read_text().count("<failure")
sys.exit(1 if failed else 0)
