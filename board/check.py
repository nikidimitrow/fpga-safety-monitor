#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the monitor on a real GateMateA1-EVB from a Linux PC. Needs Python and nothing else.

    board/check.py [PORT]               every check; asks for the button and the E-stop loop
    board/check.py [PORT] --drive V W   start, then command V mm/s and W mrad/s until Ctrl-C,
                                        for measurements on the header

The times are taken on the PC, on the far side of USB, so they come out a few milliseconds
too long. The exact ones are for the oscilloscope: see board/README.md. With RESULTS_JSON=FILE
the numbers are kept in a file.
"""
import argparse
import collections
import glob
import json
import os
import random
import re
import select
import sys
import termios
import time
import tty

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
from frame import encode  # noqa: E402

TRIPPED, READY, RUN = 0, 1, 2
FAULT = ["power-up", "E-stop", "watchdog", "envelope", "illegal state", "no start"]
PERIOD = 0.02                                   # seconds between commands
STAND, MOVE = (0, 0), (800, 200)                # mm/s, mrad/s
LINE = re.compile(rb"([0-3]) ([0-5]) ([01]) ([01]) ([0-9A-F]{4}) ([0-9A-F]{4})")
Report = collections.namedtuple("Report", "t state fault closed button v w")


class Failed(Exception):
    pass


def expect(ok, text):
    if not ok:
        raise Failed(text)


def tripped(report):
    return report.state != RUN


class Board:
    """Commands out, report lines in. board/report.sv says what a line means."""

    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        mode = termios.tcgetattr(self.fd)
        mode[4] = mode[5] = termios.B1000000
        termios.tcsetattr(self.fd, termios.TCSANOW, mode)
        self.seq, self.rest, self.now = random.randrange(65536), b"", None
        self.sent_at, self.longest_gap, self.unreadable = time.monotonic(), 0.0, 0
        self.may_go_quiet = False

    # -- the controller -----------------------------------------------------
    def send(self, frame):
        t = time.monotonic()
        self.longest_gap = max(self.longest_gap, t - self.sent_at)
        self.sent_at = t
        os.write(self.fd, frame)

    def command(self, v, w):
        self.seq = (self.seq + 1) & 0xFFFF
        self.frame = encode(self.seq, v, w)
        self.send(self.frame)

    def drive(self, commands, until=None):
        """A healthy controller: one new command every 20 ms. Returns the reports."""
        got, due = [], time.monotonic()
        for v, w in commands:
            self.command(v, w)
            due = max(due + PERIOD, time.monotonic())
            new = self.listen(due - time.monotonic(), until)
            got += new
            if until and any(map(until, new)):
                break
        return got

    # -- the report line ----------------------------------------------------
    def listen(self, seconds, until=None):
        """The reports of the next seconds, or up to the one that until is waiting for."""
        got, end = [], time.monotonic() + seconds
        while select.select([self.fd], [], [], max(0, end - time.monotonic()))[0]:
            data = os.read(self.fd, 4096)
            if not data:
                sys.exit("the serial port is gone")
            t, new = time.monotonic(), []
            self.longest_gap = max(self.longest_gap, t - self.sent_at)
            *lines, self.rest = (self.rest + data).split(b"\n")
            for line in lines:
                if m := LINE.fullmatch(line):
                    v, w = (int.from_bytes(bytes.fromhex(x.decode()), "big", signed=True)
                            for x in m.groups()[4:])
                    new.append(Report(t, *map(int, m.groups()[:4]), v, w))
                else:
                    self.unreadable += 1
            if new:
                got += new
                self.now = new[-1]
            if t >= end or until and any(map(until, new)):
                break
        if self.quiet() and not self.may_go_quiet:
            sys.exit("the board has gone quiet: is the bitstream still loaded?")
        return got

    def quiet(self):
        return self.now is not None and time.monotonic() - self.now.t > 0.5

    # -- the operator -------------------------------------------------------
    def ask(self, text, done):
        print(f"   >> {text}", flush=True)
        if not any(map(done, self.listen(120, done))):
            sys.exit("no answer for two minutes")

    def reset(self):
        """After a trip only a person can go on."""
        if not self.now.closed:
            self.ask("close the E-stop loop: connect pins 1 and 3 of BANK_NA1", lambda r: r.closed)
        self.ask("press FPGA_BUT1 and let it go", lambda r: r.state == READY)

    def start(self):
        """Torque on, at standstill, unless it is on already."""
        if self.now.state != RUN:
            self.reset()
            self.drive([STAND] * 25, lambda r: r.state == RUN)
            expect(self.now.state == RUN, "standstill commands after the button do not start it")


# Every check returns what it measured, or raises Failed.

def frames_without_the_button(b):
    """Good commands, but nobody has pressed the button"""
    b.listen(6, lambda r: r.state == TRIPPED)   # an earlier reset may still have to expire
    got = b.drive([STAND] * 50 + [MOVE] * 50)
    expect(all(r.state == TRIPPED for r in got), "torque without the button")
    return {"commands": 100}


def reset_without_a_start(b):
    """Button pressed, but no standstill command follows"""
    b.reset()
    t0 = b.now.t
    b.drive([MOVE] * 350, lambda r: r.state != READY)
    expect(b.now.state != RUN, "it starts on a command to move")
    expect(b.now.state == TRIPPED and b.now.fault == 5, "the reset does not expire")
    seconds = round(b.now.t - t0, 3)
    expect(4.95 < seconds < 5.2, f"the reset expires after {seconds} s")
    expect(all(r.state == TRIPPED for r in b.drive([STAND] * 25)), "it starts after that")
    return {"expired_after_s": seconds}


def a_minute_of_driving(b):
    """3000 different commands, one every 20 ms"""
    b.start()
    rng = random.Random(7)
    sent = [(rng.randint(-900, 2000), rng.randint(-700, 700)) for _ in range(3000)]
    b.longest_gap = 0.0
    seen, todo, damaged = set(), sent, 0
    while todo:
        b.unreadable = 0
        seen |= {(r.v, r.w) for r in b.drive(todo, tripped)}
        gap = round(b.longest_gap * 1000, 1)
        seen |= {(r.v, r.w) for r in b.drive([STAND] * 5)}
        expect(b.now.state == RUN, f"torque goes, {FAULT[b.now.fault]}; the longest time "
                                   f"between two commands was {gap} ms on the PC")
        # A command shows in one report line, and the USB bridge may damage that. Such commands
        # are sent again. One damaged line hides two of them at most.
        todo = [c for c in sent if c not in seen]
        expect(len(todo) <= 2 * b.unreadable, f"{len(todo)} commands not seen on the output, "
                                              f"and only {b.unreadable} unreadable report lines")
        damaged += b.unreadable
    strange = seen - set(sent) - {STAND}
    expect(not strange, f"{len(strange)} commands on the output that nobody sent")
    return {"commands": len(sent), "missing": 0, "trips": 0, "longest_gap_ms": gap,
            "damaged_report_lines": damaged}


def damaged_frames(b):
    """Each of the 80 bits of a frame flipped once"""
    b.start()
    got = b.drive([MOVE] * 5)
    for bit in range(80):
        frame = bytearray(encode(b.seq + 1, 500, 100))
        frame[bit // 8] ^= 1 << (bit % 8)
        b.send(frame)
        got += b.listen(PERIOD) + b.drive([MOVE])
    expect(all(r.v != 500 for r in got), "a damaged frame is accepted")
    expect(b.now.state == RUN, f"torque goes, {FAULT[b.now.fault]}")
    return {"flipped": 80, "accepted": 0}


def time_to_trip(b, repeat):
    """From the last new command to the report that torque is off."""
    b.start()
    b.drive([MOVE] * 5)
    t0 = b.sent_at
    for _ in range(25):
        if any(map(tripped, b.listen(PERIOD, tripped))):
            break
        if repeat:
            b.send(b.frame)
    ms = round((b.now.t - t0) * 1000, 1)
    expect(b.now.state == TRIPPED, f"torque is still on after {ms} ms")
    expect(b.now.fault == 2, f"the reason is not the watchdog but {FAULT[b.now.fault]}")
    expect((b.now.v, b.now.w) == STAND, "the last command stays on the output")
    expect(99.9 < ms < 150, f"torque goes after {ms} ms")
    return {"off_after_ms": ms}


def silence(b):
    """The commands stop"""
    return time_to_trip(b, repeat=False)


def last_frame_again_and_again(b):
    """The last frame is repeated every 20 ms"""
    return time_to_trip(b, repeat=True)


def too_fast_for_the_curve(b):
    """1.8 m/s, then 1.2 rad/s, then both"""
    b.start()
    got = b.drive([(1800, 0)] * 5 + [(0, 1200)] * 5)
    expect(b.now.state == RUN and {(1800, 0), (0, 1200)} <= {(r.v, r.w) for r in got},
           "each of them alone has to pass")
    b.command(1800, 1200)
    got = b.listen(0.05, tripped)
    expect(b.now.state == TRIPPED and b.now.fault == 3, "both together do not trip it")
    expect(all((r.v, r.w) != (1800, 1200) for r in got), "the command reaches the output")
    return {"off_after_ms": round((b.now.t - b.sent_at) * 1000, 1)}


def open_loop(b):
    """The E-stop loop opens while driving, then closes again"""
    b.start()
    print("   >> pull the wire between pins 1 and 3 of BANK_NA1", flush=True)
    b.drive([MOVE] * 6000, lambda r: tripped(r) or not r.closed)
    b.drive([MOVE] * 2)
    expect(b.now.state == TRIPPED, "torque stays on")
    expect(b.now.fault == 1, f"the reason is not the E-stop but {FAULT[b.now.fault]}")
    print("   >> connect pins 1 and 3 again", flush=True)
    b.drive([STAND] * 6000, lambda r: r.closed)
    got = b.drive([STAND] * 50 + [MOVE] * 50)
    expect(b.now.closed, "the loop is still open")
    expect(all(r.state == TRIPPED for r in got), "it starts again on its own")
    return {"restarts": False}


CHECKS = [frames_without_the_button, reset_without_a_start, a_minute_of_driving, damaged_frames,
          silence, last_frame_again_and_again, too_fast_for_the_curve, open_loop]


def find(path):
    """The board has two serial ports. The right one is the one that talks."""
    paths = [path] if path else sorted(glob.glob("/dev/serial/by-id/*DirtyJTAG*"))
    if not paths:
        sys.exit("no serial port with DirtyJTAG in its name; connect the board, or name the port")
    for p in paths:
        try:
            b = Board(p)
        except (OSError, termios.error) as e:
            sys.exit(f"{p}: {e.args[1]}")
        if b.listen(0.5):
            return b
        os.close(b.fd)
    sys.exit(f"nothing comes from {' or '.join(paths)}; is the bitstream loaded, and is the "
             "jumper CLK0_EN1 closed?")


def drive_until_stopped(b, v, w):
    """The commands go on even while someone takes the clock away."""
    print("Ctrl-C ends the commands; 100 ms later the watchdog trips")
    b.may_go_quiet, was_quiet = True, False
    try:
        while True:
            b.start()
            print(f"commanding {v} mm/s and {w} mrad/s", flush=True)
            while b.now.state == RUN:
                b.drive([(v, w)] * 5, tripped)
                if b.quiet() != was_quiet:
                    was_quiet = b.quiet()
                    print("no reports, commands go on" if was_quiet else "reports again",
                          flush=True)
            print(f"tripped: {FAULT[b.now.fault]}", flush=True)
    except KeyboardInterrupt:
        b.listen(0.3)
        print(f"\ntripped: {FAULT[b.now.fault]}" if b.now.state == TRIPPED else "\nstill on")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("port", nargs="?")
    parser.add_argument("--drive", nargs=2, type=int, metavar=("V", "W"))
    args = parser.parse_args()
    b = find(args.port)
    print(f"{b.path}: E-stop loop {'closed' if b.now.closed else 'open'}, "
          f"last trip: {FAULT[b.now.fault]}")
    if args.drive:
        return drive_until_stopped(b, *args.drive)

    results, failed = {}, 0
    for check in CHECKS:
        print(check.__doc__, flush=True)
        try:
            result = check(b)
            print("   ok, " + ", ".join(f"{k} {v}" for k, v in result.items()), flush=True)
        except Failed as why:
            failed += 1
            result = {"failed": str(why)}
            print(f"   FAILED: {why}", flush=True)
        results[check.__name__] = result
    print(f"{len(CHECKS) - failed} of {len(CHECKS)} passed")
    if os.environ.get("RESULTS_JSON"):
        with open(os.environ["RESULTS_JSON"], "w") as f:
            json.dump(results, f, indent=2)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nstopped")
    except OSError as e:
        sys.exit(f"the serial port is gone: {e.strerror}")
