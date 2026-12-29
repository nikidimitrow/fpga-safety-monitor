# SPDX-License-Identifier: Apache-2.0
"""The test bench for another board, bench/, at its pins, with the encoder and the parser of
bench.py. The board under test is a model: its 3.3 V follow the supply after a while, and its
program sends frames after another while."""
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path[:0] = [os.path.join(ROOT, "host"), os.path.join(ROOT, "bench")]
from bench import CUT_AT, DIP_LENGTH, OFF, ON, RESET  # noqa: E402
from bench import DIP, FALLING, IS_OFF, UP, command, parse  # noqa: E402
from frame import encode  # noqa: E402

BIT_NS, CLK_NS = 1000, 100
OFF_MS = 50                                     # see run.py


async def send(signal, data):
    for byte in data:
        for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            signal.value = bit
            await Timer(BIT_NS, unit="ns")


class Bench:
    def __init__(self, dut, up_ms=8.0, down_ms=30.0, boot_ms=60.0):
        self.dut, self.up_ms, self.down_ms, self.boot_ms = dut, up_ms, down_ms, boot_ms
        self.number, self.books = 0, []
        self.edges, self.rail_edges = [], []    # (level, ns) of the supply and of the 3.3 V
        self.fed = False                        # through some other cable
        self.hang = None                        # ms of silence that the program inserts once
        dut.uart_rx_i.value = 1
        dut.frames_i.value = 0
        dut.rail_i.value = 0
        if get_sim_time("ns"):                  # every test but the first: load it again
            dut.por_q.value = 0
            dut.rst_nq.value = 0
        cocotb.start_soon(Clock(dut.clk_i, CLK_NS, unit="ns").start())

    async def ready(self):
        """Past the power-on reset, after which the outputs mean something."""
        await Timer(2 * CLK_NS, unit="ns")
        cocotb.start_soon(self.listen())
        await Timer(8 * CLK_NS, unit="ns")
        self.t0 = get_sim_time("ns")
        for part in (self.watch_supply(), self.rail(), self.program()):
            cocotb.start_soon(part)

    # -- the board under test ------------------------------------------------
    async def watch_supply(self):
        while True:
            await self.dut.power_o.value_change
            self.edges.append((int(self.dut.power_o.value), get_sim_time("ns")))

    async def rail(self):
        """The 3.3 V follow the supply, up after up_ms and down after down_ms. Anything shorter
        they ride through."""
        level, since = 0, 0.0
        while True:
            await Timer(10, unit="us")
            want = int(self.dut.power_o.value) or self.fed
            since = since + 0.01 if want != level else 0.0
            if since >= (self.up_ms if want else self.down_ms):
                level, since = int(want), 0.0
                self.dut.rail_i.value = level
                self.rail_edges.append((level, get_sim_time("ns")))

    async def program(self):
        """A new frame every 20 ms, from boot_ms after the 3.3 V or after the reset."""
        while True:
            self.dut.frames_i.value = 0
            while not self.running():
                await Timer(100, unit="us")
            self.dut.frames_i.value = 1
            waited, seq = 0.0, 7
            while self.running():
                await Timer(100, unit="us")
                waited += 0.1
                if waited >= self.boot_ms:
                    break
            while self.running():
                await send(self.dut.frames_i, encode(seq, 3, -seq))
                seq += 1
                pause = 19.9
                if self.hang and seq == 12:
                    pause, self.hang = self.hang, None
                await Timer(round(pause * 1000), unit="us")

    def running(self):
        return int(self.dut.rail_i.value) == 1 and int(self.dut.reset_o.value) == 0

    # -- the PC --------------------------------------------------------------
    async def listen(self):
        line = b""
        while True:
            await FallingEdge(self.dut.uart_tx_o)
            await Timer(BIT_NS // 2, unit="ns")
            byte = 0
            for i in range(8):
                await Timer(BIT_NS, unit="ns")
                byte |= int(self.dut.uart_tx_o.value) << i
            await Timer(BIT_NS, unit="ns")
            assert int(self.dut.uart_tx_o.value) == 1, "no stop bit"
            if byte == 10:
                books = parse(line)
                assert books, f"unreadable: {line}"
                self.books.append((get_sim_time("ms"), books))
                line = b""
            else:
                line += bytes([byte])

    async def do(self, what, us=0):
        self.number += 1
        await send(self.dut.uart_rx_i, command(self.number, what, us))
        return get_sim_time("ns")

    async def report(self):
        """The last line, not older than 50 ms. The LED must agree with it."""
        await Timer(3, unit="ms")
        books = self.books[-1][1]
        assert (books.state == UP) == int(self.dut.power_o.value) != int(self.dut.led_no.value)
        assert books.ack == self.number
        return books

    async def until(self, state, ms):
        for _ in range(int(ms)):
            if self.books and self.books[-1][1].state == state:
                return self.books[-1][1]
            await Timer(1, unit="ms")
        raise AssertionError(f"state {state} does not come within {ms} ms")


def close(us, ns):
    """The books count whole microseconds, and the pins pass two flip-flops."""
    return ns / 1000 - 1 <= us <= ns / 1000 + 1.3


@cocotb.test()
async def nothing_without_a_command(dut):
    """Registers with random values, no reset pin: the supply stays off, and the books start at
    zero. Every line is readable and comes every 50 ms."""
    b = Bench(dut)
    await b.ready()
    assert int(dut.power_o.value) == int(dut.reset_o.value) == 0
    await Timer(600, unit="ms")
    assert not b.edges
    books = await b.report()
    assert books.state == IS_OFF and not any(books[2:6]) and not any(books[7:13])
    times = [t for t, _ in b.books][-10:]
    assert all(50 < t2 - t1 < 52 for t1, t2 in zip(times, times[1:]))


@cocotb.test()
async def a_cut(dut):
    """On, a sign of life, off at the set microsecond, and on again no sooner than OFF_MS after
    the 3.3 V have gone. The books agree with the pins."""
    b = Bench(dut)
    await b.ready()
    await b.do(CUT_AT, 345_678)
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    on = b.edges[0][1]
    assert OFF_MS * 1e6 - 1000 < on - b.t0 < OFF_MS * 1e6 + 1000
    await Timer(200, unit="ms")
    books = await b.report()
    assert books.armed and books.cuts == 0
    assert close(books.rail_up, b.rail_edges[0][1] - on)
    assert 68_000 < books.alive < 68_300 and books.said == (3, -6 - books.frames)
    assert 5 <= books.frames <= 8 and 19_998 <= books.gap <= 20_002
    await FallingEdge(dut.power_o)
    await b.do(ON)
    await b.until(FALLING, 5)
    assert b.edges[1] == (0, on + 345_678_000)
    books = await b.report()
    assert books.on_for == 345_678 and books.cuts == 0 and not books.armed
    await b.until(UP, OFF_MS + 100)
    down = b.rail_edges[1][1]
    assert OFF_MS * 1e6 < b.edges[2][1] - down < OFF_MS * 1e6 + 500
    books = await b.report()
    assert books.cuts == 1 and close(books.rail_down, down - b.edges[1][1])
    assert books.frames == 0 and books.said == (0, 0)


@cocotb.test()
async def dips(dut):
    """Short ones that the 3.3 V ride through, one that takes them down, all exact. And a dip
    is over when it is over: the cut after it is a cut."""
    b = Bench(dut)
    await b.ready()
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    for n, us in enumerate((1, 10, 2_345, 60_000), 1):
        await Timer(100, unit="ms")
        await b.do(DIP_LENGTH, us)
        before = len(b.edges)
        await b.do(CUT_AT, 0)
        while len(b.edges) < before + 2:
            await Timer(1, unit="us")
        assert b.edges[-1][1] - b.edges[-2][1] == us * 1000
        books = await b.report()
        assert books.dips == n and books.cuts == 0 and books.state == UP
        assert bool(books.rail_down) == (us > b.down_ms * 1000)
    await b.do(CUT_AT, 0)
    await Timer(1, unit="ms")
    assert (await b.report()).state == FALLING
    assert (await b.until(IS_OFF, OFF_MS + 100)).cuts == 1


@cocotb.test()
async def fed_through_another_cable(dut):
    """The supply is off but the 3.3 V stay. No cut is counted and the supply does not return
    until they are gone, for OFF_MS without a break."""
    b = Bench(dut)
    await b.ready()
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    await Timer(100, unit="ms")
    b.fed = True
    await b.do(OFF)
    await b.do(ON)
    await Timer(1000, unit="ms")
    books = await b.report()
    assert books.state == FALLING and books.rail and books.cuts == 0 and books.rail_down == 0
    b.fed = False
    await Timer(b.down_ms + OFF_MS - 5, unit="ms")
    dut.rail_i.value = 1                        # a short comeback, and the count starts again
    await Timer(1, unit="us")
    dut.rail_i.value = 0
    t0 = get_sim_time("ns")
    assert (await b.report()).state == FALLING
    await b.until(UP, OFF_MS + 50)
    assert OFF_MS * 1e6 < b.edges[-1][1] - t0 < OFF_MS * 1e6 + 500
    assert (await b.report()).cuts == 1


@cocotb.test()
async def no_adapter(dut):
    """The switch closes and opens, but no 3.3 V come. That is not a cut."""
    b = Bench(dut, up_ms=10_000)
    await b.ready()
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    await b.do(OFF)
    books = await b.until(IS_OFF, OFF_MS + 100)
    assert books.cuts == 0 and books.rail_up == 0


@cocotb.test()
async def off_ends_everything(dut):
    """OFF in a dip, with a cut set and a dip length waiting; then ON brings none of it back."""
    b = Bench(dut)
    await b.ready()
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    await Timer(50, unit="ms")
    await b.do(DIP_LENGTH, 100_000)
    await b.do(CUT_AT, 0)
    await b.do(CUT_AT, 50_000)
    assert (await b.report()).state == DIP
    await b.do(OFF)
    books = await b.until(IS_OFF, OFF_MS + 100)
    assert books.dips == 0 and books.cuts == 1 and not books.armed
    await b.do(ON)
    await Timer(200, unit="ms")
    assert (await b.report()).state == UP


@cocotb.test()
async def commands_that_are_none(dut):
    """A number that was there already, each bit of a frame flipped, frames for the monitor."""
    b = Bench(dut)
    await b.ready()
    await b.do(OFF)
    await Timer(OFF_MS + 10, unit="ms")
    for bit in range(80):
        frame = bytearray(command(2, ON))
        frame[bit // 8] ^= 1 << (bit % 8)
        await send(dut.uart_rx_i, frame)
        await Timer(1, unit="ms")
    await send(dut.uart_rx_i, encode(2, 0, ON << 12))
    await send(dut.uart_rx_i, command(1, ON))
    assert (await b.report()).state == IS_OFF
    await b.do(ON)
    assert (await b.report()).state == UP
    await send(dut.uart_rx_i, command(2, OFF))
    assert (await b.report()).state == UP


@cocotb.test()
async def reset_and_hang(dut):
    """The reset line for the set time. The books show the silence, and that of a program that
    stops for 137 ms by itself."""
    b = Bench(dut)
    await b.ready()
    b.hang = 137.0
    await b.do(ON)
    await b.until(UP, OFF_MS + 50)
    await Timer(500, unit="ms")
    books = await b.report()
    assert 137_000 <= books.gap <= 137_201
    cocotb.start_soon(b.do(RESET, 100_000))
    await RisingEdge(dut.reset_o)
    t0 = get_sim_time("ns")
    await FallingEdge(dut.reset_o)
    assert 99_999_000 <= get_sim_time("ns") - t0 <= 100_000_000
    await Timer(200, unit="ms")
    books = await b.report()
    assert books.state == UP and 160_000 <= books.gap < 185_000


@cocotb.test()
async def a_campaign(dut):
    """Cuts and dips at random moments. The count is right at the end."""
    b = Bench(dut, up_ms=2.0, down_ms=5.0, boot_ms=10.0)
    await b.ready()
    rng = random.Random(3)
    cuts = dips = 0
    await b.do(ON)
    for _ in range(12):
        await b.until(UP, OFF_MS + 50)
        moment = rng.randrange(5_000, 60_000)
        if rng.random() < 0.6:
            dip = rng.randrange(1, 8_000)
            await b.do(DIP_LENGTH, dip)
            dips += 1
        else:
            dip = 0
            cuts += 1
        await b.do(CUT_AT, moment)
        await FallingEdge(dut.power_o)
        await Timer(1, unit="ns")
        rise, fall = b.edges[-2:]
        assert fall[1] - rise[1] == moment * 1000
        if not dip:
            await b.do(ON)
        await RisingEdge(dut.power_o)
        await Timer(1, unit="ns")
        assert not dip or b.edges[-1][1] - fall[1] == dip * 1000
        await Timer(2, unit="ms")
    books = await b.report()
    assert (books.cuts, books.dips) == (cuts, dips)
