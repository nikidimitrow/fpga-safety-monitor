#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""How much can be broken without the properties noticing?

mutants.py breaks the design in ways a person might. This script is less polite: it
takes the elaborated netlist, damages one random bit of one random cell (inverted,
stuck, or tied to a neighbour) and runs the proof again. A mutant that still proves
is either harmless or a hole in the property file, so each survivor is compared with
the original: do the two ever differ at an output?

    python3 netlist_mutants.py [mutants per module]     default 160 for the core
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RTL = os.path.join(HERE, "..", "rtl")
FILES = ["safety_core.sv", "frame_check.sv", "envelope.sv"]
PROPS = ["safety_core_props.svh", "frame_check_props.svh", "envelope_props.svh"]
SEED = 42


def out(cmd, cwd, timeout=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return "TIMEOUT"


def yosys(script, cwd):
    r = subprocess.run(["yosys", "-q", "-p", script], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-800:])


# -- does the netlist still satisfy every property? -----------------------------

ENGINES = {                                     # mode, depth, engine, as in monitor.sby
    "safety_core": ("prove", "depth 5", "smtbmc z3"),
    "frame_check": ("prove", "aigsmt z3", "abc pdr"),
    "envelope": ("bmc", "depth 1", "smtbmc z3"),
}


LIMIT_S = 400                                   # the undamaged proofs need under 90 s
slow = []


def proves(d, name, top):
    mode, option, engine = ENGINES[top]
    with open(os.path.join(d, name + ".sby"), "w") as f:
        f.write(f"[options]\nmode {mode}\n{option}\n[engines]\n{engine}\n"
                f"[script]\nread_rtlil {name}.il\n[files]\n{name}.il\n")
    log = out(["sby", "-f", name + ".sby"], d, LIMIT_S)
    verdict = re.search(r"DONE \((\w+)", log)
    shutil.rmtree(os.path.join(d, name), ignore_errors=True)
    if log == "TIMEOUT":
        slow.append(name)                       # the solver did not close it: not proved
        return False
    if not verdict or verdict.group(1) == "ERROR":
        raise SystemExit(f"{top} {name}: no verdict\n{log[-600:]}")
    return verdict.group(1) == "PASS"


# -- a survivor: can it be told from the original at any output? ----------------

def same_outputs(d, name, top):
    clean = "chformal -remove; setundef -init -zero; setundef -zero; opt_clean -purge"
    yosys(f"""read_rtlil base.il; {clean}; rename {top} gold; design -stash gold
              read_rtlil {name}.il; {clean}; rename {top} gate; design -stash gate
              design -copy-from gold -as gold gold; design -copy-from gate -as gate gate
              miter -equiv -flatten -make_assert gold gate miter; prep -flatten -top miter
              setundef -init -zero; opt -full; techmap; opt; simplemap; dffunmap
              setundef -undriven -zero; setundef -zero; aigmap; opt_clean
              write_aiger -zinit {name}_eq.aig""", d)
    log = out(["yosys-abc", "-c", f"read_aiger {name}_eq.aig; strash; scorr; scorr -F 2;"
               " print_stats; dprove -T 30"], d, 60)
    if "UNSATISFIABLE" in log or "Networks are equivalent" in log:
        return "same outputs (proved)"
    if "SATISFIABLE" in log:
        return "DIFFERENT OUTPUTS"
    return "undecided, feeds " + ", ".join(sorted(sinks(d, name)))


def sinks(d, name):
    """The registers that the damaged cell feeds directly, for the undecided ones."""
    import json
    cell, port, bit = open(os.path.join(d, name + ".txt")).read().split()
    yosys("read_rtlil base.il; write_json base.json", d)
    mod = next(iter(json.load(open(os.path.join(d, "base.json")))["modules"].values()))
    cells, names, readers = mod["cells"], {}, {}
    for n, v in mod["netnames"].items():
        if not v.get("hide_name"):
            for b in v["bits"]:
                names.setdefault(b, n)
    for c, v in cells.items():
        for p, bits in v["connections"].items():
            if v["port_directions"][p] == "input":
                for i, b in enumerate(bits):
                    readers.setdefault(b, []).append((c, p, i))
    found, todo = set(), [(cell, int(bit))]
    while todo:
        c, i = todo.pop()
        y = cells[c]["connections"].get("Y")
        for r, p, k in readers.get(y[i % len(y)], []) if y else []:
            if cells[r]["type"].endswith("dff"):
                found.add(names.get(cells[r]["connections"]["Q"][k], r))
            elif cells[r]["type"].endswith("mux") and p in "AB":
                todo.append((r, k))
            else:
                found.add(cells[r]["type"])
    return found or {port}


MODULES = [
    # top, source file, define, share of the mutants
    ("safety_core", "safety_core.sv", "FORMAL_CORE", 1.0),
    ("frame_check", "frame_check.sv", "FORMAL_FRAME", 0.4),
    ("envelope", "envelope.sv", "FORMAL_ENVELOPE", 0.25),
]


def main():
    n_core = int(sys.argv[1]) if len(sys.argv) > 1 else 160
    clean_run = True
    for top, src, define, share in MODULES:
        with tempfile.TemporaryDirectory(prefix="netlist_") as d:
            for f in FILES:
                shutil.copy(os.path.join(RTL, f), d)
            for f in PROPS:
                shutil.copy(os.path.join(HERE, f), d)
            n = round(n_core * share)
            # Only cells that come from the design itself, never from its properties.
            yosys(f"read_verilog -formal -sv -D{define} -DFORMAL_INVARIANTS {' '.join(FILES)};"
                  f" prep -flatten -top {top}; async2sync; dffunmap; write_rtlil base.il;"
                  f" select -set dut a:src=*{src}:* a:src=*_props.svh* %d;"
                  f" mutate -list {n} -seed {SEED} -o list.txt @dut", d)
            if not proves(d, "base", top):
                raise SystemExit(f"{top}: the undamaged netlist does not prove, so nothing below counts")
            muts = [m.strip() for m in open(os.path.join(d, "list.txt")) if m.startswith("mutate")]

            def one(item):
                i, m = item
                name = f"m{i}"
                cmd = re.sub(r" -src \S+", "", m)
                where = re.search(r"-cell (\S+) -port \\?(\S+) -portbit (\d+)", m).groups()
                with open(os.path.join(d, name + ".txt"), "w") as f:
                    f.write(" ".join(where))
                yosys(f"read_rtlil base.il; {cmd}; write_rtlil {name}.il", d)
                if not proves(d, name, top):
                    return None
                return same_outputs(d, name, top), m

            with ThreadPoolExecutor(os.cpu_count()) as pool:
                res = list(pool.map(one, enumerate(muts)))
            left = [r for r in res if r]
            late = f" ({len(slow)} of them by running out of time)" if slow else ""
            slow.clear()
            print(f"{top}: {len(muts)} mutants, {len(muts) - len(left)} rejected by the proof{late}, "
                  f"{len(left)} still prove", flush=True)
            for verdict, m in left:
                mode, cell, port, bit = re.search(
                    r"-mode (\S+) .*?-cell (\S+) -port (\S+) -portbit (\d+)", m).groups()
                lines = " ".join(re.findall(r"-src (\S+?:\d+)", m)[:1])
                print(f"    {mode:7} {port}[{bit}] at {lines:22} {verdict}", flush=True)
                clean_run &= not verdict.startswith("DIFFERENT")
    sys.exit(0 if clean_run else 1)


if __name__ == "__main__":
    main()
