#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Break the design on purpose and see which check notices.

Each mutant is a small, plausible mistake in the RTL. Three checks look at it:

  bounded, real timers    80 clock cycles from reset, parameters as shipped
  bounded, short timers   60 clock cycles from reset, timers cut to a few cycles
  proof, real timers      the unbounded proof from monitor.sby

For the test bench it is 30 cycles both times, and the proof is the one from bench.sby.

A bounded check that finds nothing says "nothing in 80 cycles". The proof either
closes or it does not; for a mutant it must not.

    python3 mutants.py            all of them, in the monitor
    python3 mutants.py --bench    all of them, in the test bench for another board
    python3 mutants.py NAME ...   only these
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
RTL_FILES = ["safety_core.sv", "frame_check.sv", "envelope.sv", "power_bench.sv"]
RTL = {f: os.path.join(ROOT, "bench" if f == "power_bench.sv" else "rtl", f) for f in RTL_FILES}
PROPS = ["safety_core_props.svh", "frame_check_props.svh", "envelope_props.svh",
         "power_bench_props.svh"]

SHORT = ("chparam -set WDT_CYCLES 24 -set HOLD_CYCLES 3 -set WAIT_CYCLES 24 -set PUMP_HALF 2 "
         "-set GAP_CYCLES 20 safety_core")

# name, part, file, what went wrong, [(old text, new text), ...]
MUTANTS = [
    ("abs16", "envelope", "envelope.sv",
     "|v| computed in 16 signed bits, so -32768 stays negative",
     [("  wire        in_v  = (v_abs <= 17'(V_MAX));",
       "  wire signed [15:0] v_mag16 = v_i[15] ? -v_i : v_i;\n"
       "  wire        in_v  = (v_mag16 <= $signed(16'(V_MAX)));")]),
    ("two_clamps", "envelope", "envelope.sv",
     "speed and yaw rate limited, their product not",
     [("in_v && in_w && (32'(alat) <= ALAT_MAX)", "in_v && in_w")]),
    ("half_crc", "frame", "frame_check.sv",
     "only one of the two CRC bytes compared",
     [("({rx_byte_i, data_q[55:48]} == ~crc_q)", "(data_q[55:48] == ~crc_q[7:0])")]),
    ("any_id", "frame", "frame_check.sv",
     "frames of another sender accepted",
     [("idx_q <= (rx_byte_i == DATA_ID) ? 4'd2 : 4'd0;", "idx_q <= 4'd2;")]),
    ("second_sof", "frame", "frame_check.sv",
     "a stray 0xA5 just before a good frame hides the frame",
     [("4'd1: if (rx_byte_i != SOF) begin", "4'd1: begin")]),
    ("heartbeat", "core", "safety_core.sv",
     "any byte on the link feeds the watchdog",
     [("wdt_q <= (state_q == RUN) ?", "wdt_q <= (state_q == RUN && !rx_valid_i) ?")]),
    ("repeat_ok", "core", "safety_core.sv",
     "a repeated frame counts as a fresh one",
     [("synced_q && (step != '0) && ", "synced_q && ")]),
    ("one_late", "core", "safety_core.sv",
     "watchdog compares with > instead of >=",
     [("(wdt_q >= WdtW'(WDT_CYCLES - 1))", "(wdt_q > WdtW'(WDT_CYCLES - 1))")]),
    ("wdt_16bit", "core", "safety_core.sv",
     "watchdog counter is 16 bits wide and never reaches 999,999",
     [("WdtW = $clog2(WDT_CYCLES);", "WdtW = 16;"),
      ("(wdt_q >= WdtW'(WDT_CYCLES - 1))", "(32'(wdt_q) >= WDT_CYCLES - 1)")]),
    ("ignore_bad", "core", "safety_core.sv",
     "a command outside the envelope is dropped, not a reason to stop",
     [("if (fresh && !env_ok) begin", "if (1'b0) begin"),
      ("end else if (fresh) begin", "end else if (fresh && env_ok) begin")]),
    ("self_heal", "core", "safety_core.sv",
     "after a watchdog trip the machine re-arms by itself",
     [("              state_q <= TRIPPED;\n              fault_q <= F_WATCHDOG;",
       "              state_q <= READY;\n              fault_q <= F_WATCHDOG;")]),
    ("on_press", "core", "safety_core.sv",
     "reset takes effect while the button is still down",
     [("wire              reset_evt = hold_done && !btn;",
       "wire              reset_evt = hold_done;")]),
    ("taped_down", "core", "safety_core.sv",
     "a button held since before the trip counts as a reset",
     [("end else if (btn_idle_q && !hold_done) begin", "end else if (!hold_done) begin")]),
    ("armed_forever", "core", "safety_core.sv",
     "a reset never expires, so the start may come hours later",
     [("READY: if (wait_expired) begin", "READY: if (1'b0) begin")]),
    ("rolling_start", "core", "safety_core.sv",
     "torque returns on any fresh frame, moving or not",
     [("if (fresh && zero_cmd) begin", "if (fresh && env_ok) begin")]),
    ("estop_clocked", "core", "safety_core.sv",
     "E-stop reaches the output only through flip-flops",
     [("pump_q && torque_ok_o && estop_ni;", "pump_q && torque_ok_o;")]),
    ("estop_forgets", "core", "safety_core.sv",
     "closing the E-stop loop again restores torque",
     [("if (!estop_ok) begin\n        state_q <= TRIPPED;\n"
       "        if (state_q != TRIPPED) fault_q <= F_ESTOP;\n      end else begin",
       "begin")]),
    ("dead", "core", "safety_core.sv",
     "torque is never enabled at all",
     [("if (fresh && zero_cmd) begin", "if (1'b0) begin")]),
]

BENCH_MUTANTS = [(name, "bench", "power_bench.sv", what, edits) for name, what, edits in [
    ("no_wait", "the supply may return before the rail is down",
     [("FALLING: if (down) ", "FALLING: if (1'b1) "), ("if (on_q && down) ", "if (on_q) ")]),
    ("comes_back", "a rail that returns while the board is off does not hold the supply back",
     [("if (on_q && down) ", "if (on_q) ")]),
    ("bounce", "a rail that bounces does not start the wait again",
     [("if (power_o || rail_o) low_q <= '0;\n      else if (!down)        low_q",
       "if (power_o)                low_q <= '0;\n      else if (!down && !rail_o) low_q")]),
    ("count_dead", "a cut counts although the board never had its 3.3 V",
     [("if (power_o && rail_o) ran_q <= 1'b1;", "if (power_o) ran_q <= 1'b1;")]),
    ("count_early", "a cut counts when the supply goes off, not when the rail is down",
     [("if (state_o == FALLING && next == OFF) begin", "if (off_now && next == FALLING) begin")]),
    ("one_late", "the set time is compared with > instead of >=",
     [("time_o >= cut_at_q", "time_o > cut_at_q")]),
    ("long_first", "the first microsecond is one clock cycle too long",
     [("        pre_q  <= PreW'(1);", "        pre_q  <= '0;")]),
    ("wrap", "the clock starts again at zero after 268 seconds",
     [("if (tick && time_o != FOREVER)", "if (tick)")]),
    ("sticky_cut", "the set time outlives its cut",
     [("      if (off_now)                      armed_o <= 1'b0;\n", "")]),
    ("sticky_dip", "the length of a dip outlives it, so the next cut is a dip",
     [("      if (state_o == DIP && next != DIP) dip_q  <= '0;\n", "")]),
    ("echo", "a command that arrives twice is carried out twice",
     [("cmd_valid_i && (first_q || cmd_seq_i != ack_o)", "cmd_valid_i")]),
    ("stale_on", "ON is remembered while the supply is on, so a cut does not last",
     [("if (state_o != DIP && !power_o && !on_now) on_q <= 1'b1;", "on_q <= 1'b1;")]),
    ("deaf_dip", "OFF in a dip is lost and the supply comes back",
     [("(next == UP || next == DIP)) next = FALLING;", "next == UP && state_o == UP) next = FALLING;")]),
]]


def sby(workdir, name, mode, depth, engine, script, timeout=600):
    """Run one SymbiYosys job; return (verdict, first failed requirement, step)."""
    cfg = ["[options]", f"mode {mode}"]
    if depth:
        cfg.append(f"depth {depth}")
    if engine.startswith("abc"):
        cfg.append("aigsmt z3")                 # replays the trace that abc finds
    cfg += ["[engines]", engine, "[script]", *script, "[files]", *RTL_FILES, *PROPS, ""]
    with open(os.path.join(workdir, name + ".sby"), "w") as f:
        f.write("\n".join(cfg))
    try:
        out = subprocess.run(["sby", "-f", name + ".sby"], cwd=workdir, text=True,
                             capture_output=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", "", ""
    m = re.search(r"DONE \((\w+)", out)
    verdict = m.group(1) if m else "ERROR"
    # Prefer a requirement (P.., E.. or B..) over a helper invariant (I_..).
    hits = re.findall(r"failed assertion \S*?([PEBI]\d?\w*) at \S+(?: step (\d+))?", out)
    hits.sort(key=lambda h: h[0].startswith("I_"))
    return verdict, (hits[0][0] if hits else ""), (hits[0][1] if hits else "")


def scripts(part):
    """Yosys script lines for (bounded real, bounded short, proof), with engine and depth."""
    if part == "envelope":
        s = ["read_verilog -formal -sv -DFORMAL_ENVELOPE envelope.sv", "prep -top envelope"]
        job = ("bmc", 1, "smtbmc z3", s)
        return job, job, job
    if part == "bench":
        rd = "read_verilog -formal -sv -DFORMAL_BENCH{} power_bench.sv"
        short = "chparam -set US_CYCLES 2 -set OFF_US 3 power_bench"
        top = "prep -top power_bench"
        return (("bmc", 30, "abc bmc3", [rd.format(""), top]),
                ("bmc", 30, "abc bmc3", [rd.format(""), short, top]),
                ("prove", 3, "smtbmc z3", [rd.format(" -DFORMAL_INVARIANTS"), top]))
    if part == "frame":
        rd = "read_verilog -formal -sv -DFORMAL_FRAME{} frame_check.sv"
        short = "chparam -set GAP_CYCLES 20 frame_check"
        top = "prep -top frame_check"
        return (("bmc", 80, "abc bmc3", [rd.format(""), top]),
                ("bmc", 60, "abc bmc3", [rd.format(""), short, top]),
                ("prove", None, "abc pdr", [rd.format(" -DFORMAL_INVARIANTS"), top]))
    rd = ("read_verilog -formal -sv -DFORMAL_CORE{} "
          "safety_core.sv frame_check.sv envelope.sv")
    top = "prep -flatten -top safety_core"
    return (("bmc", 80, "abc bmc3", [rd.format(""), top]),
            ("bmc", 60, "abc bmc3", [rd.format(""), SHORT, top]),
            ("prove", 5, "smtbmc z3", [rd.format(" -DFORMAL_INVARIANTS"), top]))


def cover_job():
    rd = ("read_verilog -formal -sv -DFORMAL_CORE "
          "safety_core.sv frame_check.sv envelope.sv")
    return ("cover", 34, "smtbmc z3", [rd, SHORT, "prep -flatten -top safety_core"])


def run(name, part, fname, edits):
    with tempfile.TemporaryDirectory(prefix=f"mutant_{name}_") as d:
        for f in RTL_FILES:
            shutil.copy(RTL[f], d)
        for f in PROPS:
            shutil.copy(os.path.join(HERE, f), d)
        path = os.path.join(d, fname)
        text = open(path).read()
        for old, new in edits:
            if text.count(old) != 1:
                raise SystemExit(f"{name}: expected exactly one match for:\n{old}")
            text = text.replace(old, new)
        with open(path, "w") as f:
            f.write(text)
        jobs = dict(zip(("real", "short", "proof"), scripts(part)))
        if part == "frame" and not edits:       # without the invariants the solver has to
            del jobs["real"], jobs["short"]     # compare two CRCs bit by bit: hours
        done = {n: sby(d, n, *job) for n, job in jobs.items()}
        res = [done.get(n, ("SKIPPED", "", "")) for n in ("real", "short", "proof")]
        # Only a design that passes everything still has to show that it can run at all.
        cov = sby(d, "cover", *cover_job()) if part == "core" and all(
            r[0] == "PASS" for r in res) else None
        for r in [*res, cov or ("PASS",)]:
            if r[0] in ("ERROR", "TIMEOUT"):
                raise SystemExit(f"{name}: a check ended with {r[0]}, so its verdict means nothing")
        return res, cov


def cell(r):
    verdict, prop, step = r
    if verdict == "SKIPPED":
        return "-"
    if verdict == "PASS":
        return "finds nothing"
    if verdict == "FAIL":
        return f"{prop or '?'}" + (f" at {step}" if step else "")
    if verdict == "UNKNOWN":
        return f"does not close ({prop})" if prop else "does not close"
    return verdict


def main():
    want = sys.argv[1:]
    table = [("original", "envelope", "envelope.sv", "no change", []),
             ("original", "frame", "frame_check.sv", "no change", []),
             ("original", "core", "safety_core.sv", "no change", [])] + MUTANTS
    bench = [("original", "bench", "power_bench.sv", "no change", [])] + BENCH_MUTANTS
    if want == ["--bench"]:
        table = bench
    elif want:
        table = [m for m in table + bench if m[0] in want]
    print(f"{'mutant':14} {'bounded, real timers':28} {'bounded, short timers':32} "
          f"{'proof, real timers':44} time")
    missed = [0, 0, 0]
    bad = False
    for name, part, fname, what, edits in table:
        t = time.time()
        res, cov = run(name, part, fname, edits)
        proof = cell(res[2]) if res[2][0] != "PASS" else "PASS"
        if cov is not None:
            proof += ", cover " + ("reached" if cov[0] == "PASS" else "NOT reached")
        label = name if edits else f"({part})"
        print(f"{label:14} {cell(res[0]):28} {cell(res[1]):32} {proof:44} "
              f"{time.time() - t:4.0f} s   # {what}", flush=True)
        caught = [r[0] in ("FAIL", "UNKNOWN") for r in res]
        if cov is not None and cov[0] != "PASS":
            caught[2] = True
        if edits:
            missed = [m + (not c) for m, c in zip(missed, caught)]
            bad |= not caught[2]
        else:
            bad |= any(caught)
    n = sum(1 for m in table if m[4])
    if n:
        print(f"\n{n} mutants. Missed by the bounded check with real timers: {missed[0]}, "
              f"with short timers: {missed[1]}, by the proof and cover: {missed[2]}.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
