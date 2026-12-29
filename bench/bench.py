#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Switch a board on and off through the FPGA, or cut its supply a thousand times at random.

    bench.py status
    bench.py on                      returns when the board has its 3.3 V
    bench.py off                     returns when the board has really been without power
    bench.py cut S [--dip MS]        off S seconds after switching on, to the microsecond;
                                     with --dip on again MS milliseconds later, just as exact
    bench.py reset MS                hold the reset button
    bench.py campaign N --log FILE   N cuts, and after each one the board has to start again

Needs Linux, Python and nothing else. bench/README.md has the wiring and the campaigns.
"""
import argparse
import collections
import datetime
import fcntl
import glob
import json
import os
import random
import re
import select
import signal
import statistics
import struct
import subprocess
import sys
import termios
import time
import tty

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
from frame import SOF, crc16_dnp  # noqa: E402

DATA_ID = 0x50
ON, OFF, CUT_AT, DIP_LENGTH, RESET = 1, 2, 3, 4, 5          # commands
FALLING, IS_OFF, UP, DIP = 0, 1, 2, 3                       # states
STATE = ["off, but the rail is not down yet", "off", "on", "in a dip"]
LONGEST = (2**28 - 1) / 1e6                                 # seconds
ALIVE = 10                                                  # new frames in a row
FED = ("the supply is off, but the 3.3 V of the board do not go down. It is fed through some "
       "other cable, or its 5 V take too long to empty")

LINE = re.compile(rb"([0-9A-F]{4})0([0-3])([01])([01]) " + rb"([0-9A-F]{8}) " * 10
                  + rb"([0-9A-F]{4})")
Books = collections.namedtuple("Books", "ack state armed rail cuts dips time rail_up rail_down "
                                        "on_for alive frames gap said")


class Failed(Exception):
    pass


def command(number, what, us=0):
    """Ten bytes, like those for the monitor, with 32 bits in place of v and w."""
    body = struct.pack("<BHI", DATA_ID, number, what << 28 | us)
    return bytes([SOF]) + body + struct.pack("<H", crc16_dnp(body))


def parse(line):
    """A report line, or None if it is damaged. bench/bench_top.sv has the order of the words."""
    m = LINE.fullmatch(line)
    if m and int(m.groups()[-1], 16) == crc16_dnp(line[:-4]):
        *books, said = (int(x, 16) for x in m.groups()[:-1])
        return Books(*books, struct.unpack("<hh", struct.pack("<I", said)))
    return None


class Bench:
    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tty.setraw(self.fd)
        mode = termios.tcgetattr(self.fd)
        mode[4] = mode[5] = termios.B1000000
        termios.tcsetattr(self.fd, termios.TCSANOW, mode)
        self.rest, self.heard = b"", time.monotonic()
        self.now, self.reports = None, []       # the last one, and all since the last clear()

    def wait(self, done, seconds):
        """The first report that done is waiting for, or None."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if select.select([self.fd], [], [], min(left, 0.5))[0]:
                data = os.read(self.fd, 4096)
                if not data:
                    raise Failed("the serial port is gone")
                *lines, self.rest = (self.rest + data).split(b"\n")
                for books in filter(None, map(parse, lines)):
                    self.now, self.heard = books, time.monotonic()
                    self.reports.append(books)
                    if done(books):
                        return books
            if self.now and time.monotonic() - self.heard > 1:
                raise Failed("the FPGA has gone quiet: is the bitstream still loaded?")
        return None

    def do(self, what, seconds=0.0):
        """Sent until it is acknowledged. The FPGA carries out each number once."""
        number = (self.now.ack + 1) & 0xFFFF
        for _ in range(5):
            os.write(self.fd, command(number, what, round(seconds * 1e6)))
            if self.wait(lambda b: b.ack == number, 0.3):
                return
        raise Failed("the FPGA does not acknowledge commands")

    def on(self):
        if self.now.state != UP:
            self.do(ON)
            if not self.wait(lambda b: b.state == UP, 10):
                self.do(OFF)                    # or it would come on later, on its own
                raise Failed(FED)
        if not self.now.rail and not self.wait(lambda b: b.rail, 5):
            raise Failed("the supply is on, but the 3.3 V of the board do not come")
        return self.now

    def off(self):
        self.do(OFF)
        if not self.wait(lambda b: b.state == IS_OFF and not b.rail, 10):
            raise Failed(FED)
        return self.now

    def cut(self, seconds, dip=0.0):
        """Off so many seconds after switching on, or at once if they have passed."""
        self.do(DIP_LENGTH, dip)
        self.do(CUT_AT, seconds)


def find(path):
    """The board has two serial ports. The right one is the one that talks."""
    paths = [path] if path else sorted(glob.glob("/dev/serial/by-id/*DirtyJTAG*"))
    if not paths:
        raise Failed("no serial port with DirtyJTAG in its name; connect the FPGA board, or name "
                     "the port with --port")
    for p in paths:
        try:
            bench = Bench(p)
        except BlockingIOError:
            raise Failed(f"{p} is in use by another bench.py") from None
        except (OSError, termios.error) as e:
            raise Failed(f"{p}: {e.args[1]}") from None
        if bench.wait(lambda b: True, 0.5):
            return bench
        os.close(bench.fd)
    raise Failed(f"nothing readable comes from {' or '.join(paths)}; is build/bench.bit loaded?")


def describe(b):
    text = f"supply {STATE[b.state]}, 3.3 V {'up' if b.rail else 'down'}, for {b.time / 1e6:.3f} s"
    text += "; a cut is set" if b.armed else ""
    if b.state == UP:
        text += f"; 3.3 V came after {b.rail_up / 1e3:.3f} ms" if b.rail_up else ""
        text += "; no frames" if not b.frames else (
            f"; the first frame after {b.alive / 1e6:.3f} s, {b.frames} so far, longest silence "
            f"{b.gap / 1e3:.3f} ms, last message {b.said}")
    elif b.on_for:
        text += f"; before that on for {b.on_for / 1e6:.6f} s"
        text += f", 3.3 V went after {b.rail_down / 1e3:.3f} ms" if b.rail_down else ""
    return text + f"\nsince the FPGA was loaded: cuts {b.cuts}, dips {b.dips}"


# -- the campaign -------------------------------------------------------------

def come_up(bench, args):
    """Supply on, and a sign of life within the limit: seconds from on, or None."""
    bench.on()
    if not args.alive:
        books = bench.wait(lambda b: b.frames >= ALIVE, args.limit)
        return books and books.alive / 1e6
    end = time.monotonic() + args.limit
    while time.monotonic() < end:
        since = time.monotonic() - bench.now.time / 1e6
        try:
            if subprocess.run(args.alive, shell=True, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=args.limit).returncode == 0:
                return round(time.monotonic() - since, 3)
        except subprocess.TimeoutExpired:
            break
        bench.wait(lambda b: False, 0.2)
    return None


def one_cut(bench, args, moment, dip):
    """The books of the cut, and the last ones with frames before it, if there were any."""
    job = None
    if args.during == "boot":
        bench.off()
        bench.cut(moment, dip)
        limit = moment + 20
    else:
        if args.start:
            job = subprocess.Popen(args.start, shell=True, start_new_session=True,
                                   stdin=subprocess.DEVNULL)
        bench.wait(lambda b: False, moment)
        limit = 10
    count = (bench.now.cuts, bench.now.dips)
    bench.reports.clear()
    if args.during == "boot":
        bench.do(ON)
    else:
        bench.cut(0, dip)
    books = bench.wait(lambda b: (b.cuts, b.dips) != count, limit)
    if job:                                     # it talks to a board that has lost its power
        try:
            os.killpg(job.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        job.wait()
    if not books:
        raise Failed(f"the supply was cut after {moment:.6f} s, but the 3.3 V of the board did not "
                     f"come and go with it.\n{describe(bench.now)}")
    lively = [b for b in bench.reports if b.frames and (b.cuts, b.dips) == count]
    return books, lively[-1] if lively else None


def campaign(bench, args):
    plan = {k: getattr(args, k)
            for k in ("during", "window", "dip", "burst", "start", "alive", "limit", "seed")}
    with open(args.log, "a+") as log:
        log.seek(0)
        try:
            head, *records = [json.loads(line) for line in log] or [None]
        except ValueError:
            raise Failed(f"{args.log} has a line that is not JSON") from None
        if head and head["plan"] != plan:
            raise Failed(f"{args.log} belongs to a campaign with other settings: {head['plan']}")
        if records and records[-1].get("boot_s", 0) is None:
            raise Failed(f"{args.log} ends with a board that did not start again")

        def write(record):
            log.write(json.dumps(record) + "\n")
            log.flush()
            os.fsync(log.fileno())

        if not head:
            write({"plan": plan, "from": datetime.datetime.now().isoformat(timespec="seconds")})
        bench.off()
        if come_up(bench, args) is None:
            raise Failed(f"no sign of life within {args.limit} s, before the first cut")
        for n in range(len(records) + 1, args.cuts + 1):
            rng = random.Random(f"{args.seed}/{n}")          # the same after an interruption
            moment = rng.uniform(*args.window)
            dip = rng.uniform(*args.dip) / 1e3 if args.dip else 0.0
            books, last = one_cut(bench, args, moment, dip)
            record = {"n": n, "after_s": round(moment, 6), "on_for_s": books.on_for / 1e6,
                      "dip_ms": round(dip * 1e3, 3), "rail_down_ms": books.rail_down / 1e3,
                      "last_message": last and last.said,
                      "longest_silence_ms": last and last.gap / 1e3}
            if n % args.burst == 0 or n == args.cuts:
                record["boot_s"] = come_up(bench, args)
            boot = record.get("boot_s", 0)
            records.append(record)
            write(record)
            print(f"{n}/{args.cuts}  cut after {moment:.6f} s"
                  + (f" for {dip * 1e3:.3f} ms" if dip else "")
                  + (f", up again after {boot:.3f} s" if boot else ""), flush=True)
            if boot is None:
                raise Failed(f"no sign of life within {args.limit} s after cut {n}. The supply "
                             "stays on: look at the console before you touch anything")
    boots = [r["boot_s"] for r in records if "boot_s" in r]
    what = "cut" if args.burst == 1 else f"series of {args.burst}"
    bound = 100 * (1 - 0.05 ** (1 / len(boots)))
    print(f"{len(records)} cuts, and the board came up after every {what}: in {min(boots):.3f} to "
          f"{max(boots):.3f} s, half of them within {statistics.median(boots):.3f} s.\n"
          f"With 95 % confidence a {what} like these stops it in fewer than {bound:.2f} % of cases.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", help="default: the port of the FPGA board that talks")
    sub = parser.add_subparsers(dest="do", required=True)
    for name in ("status", "on", "off"):
        sub.add_parser(name)
    p = sub.add_parser("cut")
    p.add_argument("seconds", type=float)
    p.add_argument("--dip", type=float, default=0.0, metavar="MS")
    p = sub.add_parser("reset")
    p.add_argument("ms", type=float)
    p = sub.add_parser("campaign")
    p.add_argument("cuts", type=int)
    p.add_argument("--log", required=True, help="one JSON object per cut; a second start goes on")
    p.add_argument("--during", choices=("boot", "run"), default="boot",
                   help="count the window from switching on, or from the sign of life")
    p.add_argument("--window", nargs=2, type=float, default=[0.1, 20.0], metavar="S")
    p.add_argument("--dip", nargs=2, type=float, metavar="MS", help="short breaks instead of cuts")
    p.add_argument("--burst", type=int, default=1, metavar="K",
                   help="interrupt K starts in a row, and only then let the board come up")
    p.add_argument("--start", metavar="CMD", help="run this at the start of the window")
    p.add_argument("--alive", metavar="CMD", help="exit code 0 is the sign of life, not frames")
    p.add_argument("--limit", type=float, default=120.0, metavar="S")
    p.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if args.do == "campaign":
        if args.cuts < 1 or args.burst < 1:
            parser.error("a campaign needs at least one cut")
        if args.burst > 1 and (args.during == "run" or args.dip):
            parser.error("--burst is for cuts while the board starts")
    exact = args.do == "cut" and args.seconds or (
        args.do == "campaign" and args.during == "boot" and max(args.window))
    if exact > LONGEST:
        parser.error(f"the FPGA counts no further than {LONGEST:.0f} s")

    bench = find(args.port)
    if args.do in ("on", "off"):
        getattr(bench, args.do)()
    elif args.do == "cut":
        bench.cut(args.seconds, args.dip / 1e3)
    elif args.do == "reset":
        bench.do(RESET, args.ms / 1e3)
    elif args.do == "campaign":
        return campaign(bench, args)
    print(describe(bench.now))


if __name__ == "__main__":
    try:
        main()
    except Failed as why:
        sys.exit(f"bench.py: {why}")
    except KeyboardInterrupt:
        sys.exit("\nstopped; the supply stays as it is")
    except OSError as e:
        sys.exit(f"bench.py: the serial port is gone: {e.strerror}")
