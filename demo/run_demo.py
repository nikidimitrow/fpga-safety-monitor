#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Kill, freeze and hijack real ROS 2 processes and time the monitor's answer.

    make demo                     needs a sourced ROS 2 environment and build/fpga_sil
    run_demo.py [N] [WORD]        N repetitions, default 20, of the scenarios with WORD
"""
import atexit
import json
import os
import signal
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
ONLY = sys.argv[2] if len(sys.argv) > 2 else ""
OUT = os.environ.get("RESULTS_JSON")
CAUSE = {1: "E-stop", 2: "watchdog", 3: "envelope"}
started = []                                    # every process, so that none is left behind
atexit.register(lambda: [p.kill() for p in started if p.poll() is None])


def popen(cmd, **kw):
    started.append(subprocess.Popen(cmd, **kw))
    return started[-1]


class Fpga:
    """The RTL behind its serial port, plus the operator's hand on the buttons."""

    def __init__(self):
        self.p = popen([os.path.join(HERE, "..", "build", "fpga_sil")], text=True,
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.port = json.loads(self.p.stdout.readline())["port"]
        self.events, self.cv = [], threading.Condition()
        self.pause = None
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.p.stdout:
            e = json.loads(line)
            with self.cv:
                if "state" in e:
                    self.events.append(e)
                else:
                    self.pause = e["worst_pause_ms"]
                self.cv.notify_all()

    def say(self, text):
        self.p.stdin.write(text + "\n")
        self.p.stdin.flush()

    @property
    def torque(self):
        return bool(self.events and self.events[-1]["torque"])

    def wait(self, torque, timeout):
        """The event that brought torque to this value, or None."""
        with self.cv:
            ok = self.cv.wait_for(lambda: self.events and self.events[-1]["torque"] == torque, timeout)
            return self.events[-1] if ok else None


def node(script, *args):
    return popen([sys.executable, os.path.join(HERE, script), *args], text=True,
                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def stop(*procs):
    for p in procs:
        if p.poll() is None:
            p.send_signal(signal.SIGCONT)
            p.kill()
        p.wait()


def get_going(fpga):
    """Reset, start a planner, drive for a second. Also count the attempts that failed:
    ROS 2 on a desktop kernel now and then pauses for longer than the watchdog allows, or
    needs longer to start than a reset waits."""
    for nuisance in range(10):
        fpga.say("press 60")
        time.sleep(0.1)
        planner = node("planner.py")
        if fpga.wait(1, 6):                     # the reset expires after 5 s
            time.sleep(1.0)
            if fpga.torque:
                return planner, nuisance
        stop(planner)
    raise SystemExit("ten failed starts in a row: this machine is too busy for the demo")


def scenario(name, mode, inject, seconds=3.0):
    """inject(planner, bridge) does the damage; see below for what it returns."""
    fpga = Fpga()
    bridge = node("bridge.py", fpga.port, mode)
    delays, still_on, obeyed, nuisance = {}, 0, 0, 0
    for i in range(N):
        planner, failed = get_going(fpga)
        nuisance += failed
        time.sleep(0.02 * i / N)                # spread the injection over one period
        seen = len(fpga.events)
        hurt = inject(planner, bridge)
        off = fpga.wait(0, seconds)
        if off:
            delays.setdefault(CAUSE.get(off["fault"], "?"), []).append(
                round((off["t"] - hurt["at"]) * 1000, 1))
        else:
            still_on += 1
        if "command" in hurt:
            obeyed += any(e["torque"] and (e["v"], e["w"]) == hurt["command"]
                          for e in fpga.events[seen:])
        stop(planner, *hurt.get("started", []))
        if hurt.get("bridge_died"):
            bridge = node("bridge.py", fpga.port, mode)
        if not off:                             # get back to a known state for the next run
            fpga.say("estop 0")
            fpga.wait(0, 1)
            fpga.say("estop 1")
        time.sleep(0.2)
    stop(bridge)
    fpga.say("quit")
    fpga.p.wait()
    time.sleep(0.05)
    stopped = sum(len(d) for d in delays.values())
    said = [f"stopped {stopped}/{N}"]
    for cause, d in sorted(delays.items()):
        said.append(f"{len(d)} by the {cause}, {min(d)}..{max(d)} ms, median {statistics.median(d):.1f}")
    if still_on:
        said.append(f"still driving after {seconds:.0f} s: {still_on}/{N}")
    if obeyed:
        said.append(f"injected command executed: {obeyed}/{N}")
    if nuisance:
        said.append(f"nuisance trips before the injection: {nuisance}")
    print(f"{name:30} {'; '.join(said)}", flush=True)
    return {"runs": N, "stopped": stopped, "still_driving": still_on, "watched_for_s": seconds,
            "delay_ms_by_cause": delays, "injected_command_executed": obeyed,
            "nuisance_trips": nuisance, "worst_pause_ms": fpga.pause}


# Each injection says when it struck ("at") and what it left behind.

def kill_planner(planner, bridge):
    t = time.monotonic()
    planner.kill()
    return {"at": t}


def freeze_planner(planner, bridge):
    t = time.monotonic()
    planner.send_signal(signal.SIGSTOP)
    return {"at": t}


def kill_bridge(planner, bridge):
    t = time.monotonic()
    bridge.kill()
    return {"at": t, "bridge_died": True}


def hijack(v, w):
    def inject(planner, bridge):
        rogue = node("rogue.py", str(v), str(w))
        return {"at": float(rogue.stdout.readline()), "started": [rogue],
                "command": (round(v * 1000), round(w * 1000))}
    return inject


def main():
    results = json.load(open(OUT)) if OUT and os.path.exists(OUT) else {}
    results |= {"middleware": os.environ.get("RMW_IMPLEMENTATION", "default (rmw_fastrtps_cpp)"),
                "ros": os.environ.get("ROS_DISTRO", "?")}
    print(f"ROS 2 {results['ros']}, middleware {results['middleware']}, {N} runs each", flush=True)
    for name, mode, inject, seconds in [
        ("planner killed (kill -9)", "new-commands", kill_planner, 3),
        ("planner frozen (SIGSTOP)", "new-commands", freeze_planner, 3),
        ("bridge killed (kill -9)", "new-commands", kill_bridge, 3),
        ("planner killed, timer bridge", "timer", kill_planner, 5),
        ("rogue node, illegal curve", "new-commands", hijack(1.8, 1.2), 3),
        ("rogue node, legal speeds", "new-commands", hijack(-0.5, 0.3), 3),
    ]:
        if ONLY not in name:
            continue
        results[name] = scenario(name, mode, inject, seconds)
        if OUT:
            with open(OUT, "w") as f:
                json.dump(results, f, indent=2)


if __name__ == "__main__":
    main()
