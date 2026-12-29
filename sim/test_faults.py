# SPDX-License-Identifier: Apache-2.0
"""Fault injection at the UART pin, with the shipped timers (10 MHz, 1 Mbaud, 100 ms).

The robot side sends a new command every 20 ms, as a ROS 2 controller would. Each
test breaks one thing and measures how long torque stays on afterwards.
"""
import json
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Edge, First, RisingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "host"))
from frame import encode  # noqa: E402

CLK_NS = 100
BIT_NS = 1000
PERIOD_MS = 20
TRIPPED, READY, RUN = 0, 1, 2
F_ESTOP, F_WATCHDOG, F_ENVELOPE, F_NO_START = 1, 2, 3, 5
RESULTS = os.environ.get("RESULTS_JSON")


def now_us():
    return get_sim_time("ns") / 1000.0


def record(name, **values):
    """Keep the measurements, so that the write-up can quote them."""
    cocotb.log.info("MEASURED %s %s", name, values)
    if RESULTS:
        data = json.load(open(RESULTS)) if os.path.exists(RESULTS) else {}
        data[name] = values
        json.dump(data, open(RESULTS, "w"), indent=2)


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.seq = random.Random(1).randrange(65536)
        self.last_frame_end = 0.0

    async def start(self):
        d = self.dut
        d.rst_ni.value = 0
        d.uart_rx_i.value = 1
        d.estop_ni.value = 1
        d.reset_btn_i.value = 0
        self.clock = Clock(d.clk_i, CLK_NS, unit="ns")
        self.clock_task = cocotb.start_soon(self.clock.start())
        await Timer(2, unit="us")
        d.rst_ni.value = 1
        await Timer(2, unit="us")

    # -- the wire -----------------------------------------------------------
    async def send(self, data):
        for byte in data:
            for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                self.dut.uart_rx_i.value = bit
                await Timer(BIT_NS, unit="ns")
        self.last_frame_end = now_us()

    async def command(self, v, w, step=1):
        self.seq = (self.seq + step) & 0xFFFF
        await self.send(encode(self.seq, v, w))

    async def drive(self, v, w, frames, step=1):
        """A healthy controller: one new command per period."""
        for _ in range(frames):
            await self.command(v, w, step)
            await Timer(PERIOD_MS * 1000 - 100, unit="us")

    # -- the operator -------------------------------------------------------
    async def press(self, ms=60):
        self.dut.reset_btn_i.value = 1
        await Timer(ms, unit="ms")
        self.dut.reset_btn_i.value = 0
        await Timer(10, unit="us")

    async def arm(self, v=800, w=200):
        """Power-up to driving: button, two standstill commands, then motion."""
        await self.press()
        assert int(self.dut.state_o.value) == READY
        await self.drive(0, 0, 2)
        assert self.on, "two fresh standstill frames must enable torque"
        await self.drive(v, w, 3)
        assert self.on and self.output == (v, w)

    # -- observation --------------------------------------------------------
    @property
    def on(self):
        return int(self.dut.torque_ok_o.value) == 1

    @property
    def fault(self):
        return int(self.dut.fault_o.value)

    @property
    def output(self):
        return self.dut.v_o.value.to_signed(), self.dut.w_o.value.to_signed()

    async def wait_off(self, limit_ms, signal=None):
        """Microseconds from the end of the last frame until torque is off, or None."""
        signal = signal if signal is not None else self.dut.torque_ok_o
        t0, deadline = self.last_frame_end, Timer(limit_ms, unit="ms")
        while int(signal.value) == 1:
            if await First(deadline, Edge(signal)) is deadline:
                return None
        return round(now_us() - t0, 1)


async def bench(dut):
    b = Bench(dut)
    await b.start()
    return b


@cocotb.test()
async def normal_driving(dut):
    """Half a second of changing commands: every one is passed on, torque never drops."""
    b = await bench(dut)
    await b.arm()
    rng = random.Random(7)
    for _ in range(25):
        v, w = rng.randint(-900, 2000), rng.randint(-700, 700)
        await b.drive(v, w, 1)
        assert b.on and b.output == (v, w)
    record("normal_driving", frames=25, torque_dropped=False)


@cocotb.test()
async def link_goes_silent(dut):
    """The process or the whole computer dies: no more bytes."""
    b = await bench(dut)
    await b.arm()
    await b.command(800, 200)
    plain = cocotb.start_soon(b.wait_off(200, dut.heartbeat_ok_o))
    t = await b.wait_off(200)
    assert t is not None and 99_990 <= t <= 100_010 and b.fault == F_WATCHDOG
    record("link_goes_silent", monitor_us=t, heartbeat_us=await plain)


@cocotb.test()
async def frozen_buffer(dut):
    """Something below ROS keeps sending the last frame. The link looks alive."""
    b = await bench(dut)
    await b.arm()
    await b.command(800, 200)
    same = encode(b.seq, 800, 200)

    async def repeat():
        while True:
            await Timer(PERIOD_MS * 1000 - 100, unit="us")
            await b.send(same)

    cocotb.start_soon(repeat())
    t = await b.wait_off(300)
    assert t is not None and 99_990 <= t <= 100_010 and b.fault == F_WATCHDOG
    await Timer(2, unit="sec")
    assert int(dut.heartbeat_ok_o.value) == 1  # still convinced that all is well
    record("frozen_buffer", monitor_us=t, heartbeat_us=None, heartbeat_still_on_after_s=2.1)


@cocotb.test()
async def every_single_bit_flip(dut):
    """Each of the 80 frame bits flipped once, in a frame that is otherwise fresh."""
    b = await bench(dut)
    await b.arm()
    accepted = 0
    for bit in range(80):
        good = bytearray(encode(b.seq + 1, 500, 100))
        good[bit // 8] ^= 1 << (bit % 8)
        await b.send(good)
        await Timer(300, unit="us")
        accepted += b.output == (500, 100) or not b.on
        await b.drive(800, 200, 1)             # the next frame is healthy again
        assert b.on and b.output == (800, 200)
    assert accepted == 0
    record("every_single_bit_flip", flipped=80, accepted=accepted, torque_dropped=False)


@cocotb.test()
async def stray_start_bytes(dut):
    """0xA5 is how a frame begins. A few of them just before a good frame do not hide it."""
    b = await bench(dut)
    await b.arm()
    counts = (1, 2, 5)
    for n in counts:
        await b.send(b"\xa5" * n)
        await b.command(500 + n, 100)
        await Timer(10, unit="us")
        assert b.on and b.output == (500 + n, 100)
        await b.drive(800, 200, 1)
    record("stray_start_bytes", before_the_frame=list(counts), frames_lost=0)


@cocotb.test()
async def legal_speeds_illegal_curve(dut):
    """1.8 m/s is legal, 1.2 rad/s is legal, together they pull 2.16 m/s^2."""
    b = await bench(dut)
    await b.arm()
    await b.drive(1800, 0, 2)
    assert b.on
    await b.drive(0, 1200, 2)
    assert b.on
    assert b.output == (0, 1200)
    task = cocotb.start_soon(b.command(1800, 1200))
    await First(Edge(dut.torque_ok_o), Timer(1, unit="ms"))
    off = now_us()
    await task
    assert not b.on and b.fault == F_ENVELOPE and b.output == (0, 0)
    # Negative: off before the stop bit of the last byte has even finished.
    record("legal_speeds_illegal_curve", off_vs_frame_end_us=round(off - b.last_frame_end, 1),
           heartbeat_still_on=int(dut.heartbeat_ok_o.value) == 1)


@cocotb.test()
async def most_negative_number(dut):
    """-32768 has no positive counterpart in 16 bits, the classic abs() trap."""
    b = await bench(dut)
    await b.arm()
    await b.command(-32768, 0)
    await Timer(10, unit="us")
    assert not b.on and b.fault == F_ENVELOPE


@cocotb.test()
async def forged_but_legal(dut):
    """A well-formed frame from an attacker, inside the envelope: it IS accepted.

    A CRC and a counter are not authentication. The test is here so that nobody
    reads more into them.
    """
    b = await bench(dut)
    await b.arm()
    await b.send(encode(b.seq + 1, -500, 300))
    await Timer(10, unit="us")
    assert b.on and b.output == (-500, 300)
    record("forged_but_legal", accepted=True)


@cocotb.test()
async def old_recording(dut):
    """Valid frames from 20 commands ago are played back."""
    b = await bench(dut)
    await b.arm()
    await b.drive(800, 200, 20)
    old = b.seq - 20
    for k in range(4):
        await b.send(encode(old + k, 300, -300))
        await Timer(PERIOD_MS * 1000 - 100, unit="us")
        assert b.output == (800, 200)
    await Timer(40, unit="ms")
    assert not b.on and b.fault == F_WATCHDOG


@cocotb.test()
async def three_frames_lost(dut):
    """A short dropout is not a reason to stop: 80 ms between commands is tolerated."""
    b = await bench(dut)
    await b.arm()
    await b.command(800, 200)
    await Timer(4 * PERIOD_MS * 1000 - 100, unit="us")
    assert b.on
    await b.command(700, 100, step=4)
    await Timer(10, unit="us")
    assert b.on and b.output == (700, 100)


@cocotb.test()
async def estop_pressed(dut):
    """The loop opens while driving, then closes again."""
    b = await bench(dut)
    await b.arm()
    if int(dut.pump_o.value) == 0:
        await RisingEdge(dut.pump_o)
    await Timer(230, unit="ns")                # in the middle of a pump pulse
    t0 = get_sim_time("ns")
    dut.estop_ni.value = 0
    await Timer(1, unit="ns")
    pump_after_1ns = int(dut.pump_o.value)
    await First(Edge(dut.torque_ok_o), Timer(1, unit="ms"))
    latch_ns = get_sim_time("ns") - t0
    assert pump_after_1ns == 0 and not b.on and b.fault == F_ESTOP and latch_ns <= 3 * CLK_NS
    dut.estop_ni.value = 1
    await b.drive(0, 0, 10)
    await b.drive(800, 200, 10)
    assert not b.on, "closing the loop must not restart anything"
    record("estop_pressed", pump_low_within_ns=1, latched_ns=round(latch_ns), restarts=False)


@cocotb.test()
async def perfect_frames_after_a_trip(dut):
    """One second of flawless commands does not talk the monitor out of a trip."""
    b = await bench(dut)
    await b.arm()
    await Timer(150, unit="ms")
    assert not b.on
    await b.drive(0, 0, 25)
    await b.drive(800, 200, 25)
    assert not b.on and int(dut.state_o.value) == TRIPPED


@cocotb.test()
async def button_taped_down(dut):
    """Held since before the trip: letting go is not a reset. A new press is."""
    b = await bench(dut)
    await b.arm()
    dut.reset_btn_i.value = 1
    await b.drive(800, 200, 5)
    assert b.on
    await Timer(300, unit="ms")
    assert not b.on
    dut.reset_btn_i.value = 0
    await b.drive(0, 0, 5)
    assert not b.on and int(dut.state_o.value) == TRIPPED
    await b.press()
    await b.drive(0, 0, 2)
    assert b.on


@cocotb.test()
async def restart_while_commanded_to_move(dut):
    """The controller still asks for 0.8 m/s when the operator resets: nothing moves."""
    b = await bench(dut)
    await b.arm()
    await Timer(150, unit="ms")
    await b.press()
    await b.drive(800, 200, 25)
    assert not b.on and int(dut.state_o.value) == READY
    await b.drive(0, 0, 1)
    assert b.on and b.output == (0, 0)


@cocotb.test()
async def reset_without_a_start(dut):
    """The operator resets, but the controller never commands the standstill that starts
    the machine. The reset expires, however many good frames arrive in the meantime."""
    b = await bench(dut)
    dut.reset_btn_i.value = 1
    await Timer(60, unit="ms")
    dut.reset_btn_i.value = 0
    await Edge(dut.state_o)
    t0 = now_us()
    assert int(dut.state_o.value) == READY
    controller = cocotb.start_soon(b.drive(800, 200, 255))
    await First(Edge(dut.state_o), Timer(6, unit="sec"))
    waited = now_us() - t0
    assert int(dut.state_o.value) == TRIPPED and b.fault == F_NO_START
    assert abs(waited - 5_000_000) < 1
    await controller
    await b.drive(0, 0, 5)
    assert not b.on, "a standstill command after that must not start anything"
    await b.arm()
    record("reset_without_a_start", expired_after_us=round(waited, 1), late_start=False)


@cocotb.test()
async def noise_on_the_wire(dut):
    """50,000 random bytes at full line rate while armed and waiting."""
    b = await bench(dut)
    await b.press()
    rng = random.Random(3)
    turned_on = False
    for _ in range(500):
        await b.send(rng.randbytes(100))
        turned_on |= b.on
    assert not turned_on
    record("noise_on_the_wire", random_bytes=50_000, torque_enabled=False,
           heartbeat_enabled=int(dut.heartbeat_ok_o.value) == 1)


@cocotb.test()
async def clock_at_half_speed(dut):
    """The oscillator drops to 5 MHz while the controller keeps driving. The UART cannot read
    the computer any more, so no frame counts and the watchdog trips. It counts the same
    slow clock, though, and takes twice as long."""
    b = await bench(dut)
    await b.arm()
    await b.command(800, 200)
    b.clock.stop()
    Clock(dut.clk_i, 2 * CLK_NS, unit="ns").start()
    cocotb.start_soon(b.drive(800, 200, 20))
    t = await b.wait_off(300)
    assert t is not None and 199_900 <= t <= 200_100 and b.fault == F_WATCHDOG
    record("clock_at_half_speed", monitor_us=t,
           heartbeat_still_on=int(dut.heartbeat_ok_o.value) == 1)


@cocotb.test()
async def clock_stops(dut):
    """The oscillator dies while driving. No logic can react, and none has to."""
    b = await bench(dut)
    await b.arm()
    b.clock.stop()
    edge = await First(Edge(dut.pump_o), Timer(500, unit="ms"))
    assert not isinstance(edge, Edge), "no clock, so no edges for the charge pump"
    assert int(dut.heartbeat_ok_o.value) == 1  # a watchdog with a level output says go
    record("clock_stops", pump_edges_in_500_ms=0, heartbeat_still_on=True)


@cocotb.test()
async def clock_stops_and_returns(dut):
    """The oscillator comes back while the controller keeps driving. The registers hold what
    they held, so the pump goes on and nobody has pressed the button. After a short stop that
    is all; after a long one the counter has moved on too far, and the watchdog trips."""
    b = await bench(dut)
    await b.arm()
    cocotb.start_soon(b.drive(800, 200, 255))
    clock, ran_on_us = b.clock, []
    for stopped_ms in (30, 500):
        await Timer(100, unit="ms")
        assert b.on
        clock.stop()
        await Timer(stopped_ms, unit="ms")
        clock = Clock(dut.clk_i, CLK_NS, unit="ns")
        clock.start()
        back = now_us()
        await Edge(dut.pump_o)
        assert now_us() - back < 51, "the pump runs again"
        await First(Edge(dut.torque_ok_o), Timer(400, unit="ms"))
        ran_on_us.append(None if b.on else round(now_us() - back, 1))
    assert ran_on_us[0] is None and ran_on_us[1] < 100_000 and b.fault == F_WATCHDOG
    record("clock_stops_and_returns", stopped_ms=[30, 500], pump_ran_on_for_us=ran_on_us,
           button_pressed=False)
