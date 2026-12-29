#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""bench/bench.py against the compiled design with a model of a board behind it, whose boot
loader gives up after six interrupted starts. Needs `make bench-model`."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
model = subprocess.Popen([ROOT / "build" / "bench_model", "6"], stdout=subprocess.PIPE, text=True)
port = model.stdout.readline().strip()


def bench(*args):
    print("bench.py", *args, flush=True)
    p = subprocess.run([sys.executable, ROOT / "bench/bench.py", "--port", port, *map(str, args)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(p.stdout, end="", flush=True)
    return p


def cuts(log):
    return [json.loads(line) for line in open(log)][1:]


try:
    with tempfile.TemporaryDirectory() as d:
        window = ("--window", 0.05, 0.25, "--limit", 5)

        p = bench("campaign", 8, "--log", f"{d}/cuts", *window)
        assert p.returncode == 0 and "after every cut" in p.stdout
        assert all(r["after_s"] == r["on_for_s"] and r["boot_s"] < 0.5 for r in cuts(f"{d}/cuts"))

        p = bench("campaign", 10, "--log", f"{d}/cuts", *window)            # goes on
        assert p.returncode == 0 and [r["n"] for r in cuts(f"{d}/cuts")] == list(range(1, 11))

        p = bench("campaign", 5, "--log", f"{d}/dips", *window, "--during", "run", "--dip", 0.1, 60)
        assert p.returncode == 0 and len(cuts(f"{d}/dips")) == 5

        p = bench("campaign", 10, "--log", f"{d}/fives", *window, "--burst", 5)
        assert p.returncode == 0 and "after every series of 5" in p.stdout

        p = bench("campaign", 12, "--log", f"{d}/sixes", *window, "--burst", 6)
        assert p.returncode == 1 and "no sign of life within 5.0 s after cut 6" in p.stdout
        p = bench("status")                                                 # left as it was
        assert "supply on, 3.3 V up" in p.stdout and "no frames" in p.stdout

        # 10 single cuts, and one more before each of those starts; 4 at the beginning of the
        # other four campaigns; 10 in fives and 6 in the last series, and one before each series.
        assert "cuts 43, dips 5" in p.stdout                                # 10 + 10 + 4 + 12 + 7
        print("all as expected")
finally:
    model.kill()
