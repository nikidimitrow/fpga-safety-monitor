# SPDX-License-Identifier: Apache-2.0
"""The version for the GateMateA1-EVB. The monitor inside is tested in test_faults.py. Here
it is only what board/ adds: power-on reset, polarities, header pins and the report line."""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Edge, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "host"))
from frame import encode  # noqa: E402

BIT_NS = 1000


class Board:
    def __init__(self, dut):
        self.dut, self.seq, self.lines = dut, 100, []
        dut.uart_rx_i.value = 1
        dut.btn_ni.value = 1
        dut.estop_ni.value = 1
        cocotb.start_soon(Clock(dut.clk_i, 100, unit="ns").start())
        cocotb.start_soon(self.listen())

    async def listen(self):
        """The PC's end of the report line, 8N1: every line with the time of its arrival."""
        text = ""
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
                self.lines.append((get_sim_time("ms"), text))
                text = ""
            else:
                text += chr(byte)

    async def command(self, v, w):
        self.seq += 1
        for byte in encode(self.seq, v, w):
            for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                self.dut.uart_rx_i.value = bit
                await Timer(BIT_NS, unit="ns")
                assert int(self.dut.uart_copy_o.value) == bit
        await Timer(20, unit="ms")

    async def report(self):
        """The last line. The header and the LED must say the same."""
        await Timer(1, unit="ms")
        d, line = self.dut, self.lines[-1][1]
        state = int(d.state_o.value)
        assert line.startswith(f"{state} {int(d.fault_o.value)} ")
        assert int(d.torque_ok_o.value) == (state == 2)
        assert int(d.led_no.value) == (state != 2)
        return line


async def first_edge(signal):
    await Edge(signal)


@cocotb.test()
async def power_on(dut):
    """The board has no reset pin, and the monitor's registers start with random values. One
    microsecond later it is tripped, stays so without a command, and says so every 50 ms."""
    b = Board(dut)
    await Timer(1, unit="us")
    moved = cocotb.start_soon(first_edge(dut.pump_o))
    await Timer(500, unit="ms")
    assert not moved.done()
    assert await b.report() == "0 0 1 0 0000 0000"
    times = [t for t, _ in b.lines[1:]]
    assert len(times) >= 8 and all(50 < t2 - t1 < 50.5 for t1, t2 in zip(times, times[1:]))


@cocotb.test()
async def drive_and_stop(dut):
    """Button, standstill, motion, open E-stop loop."""
    b = Board(dut)
    await Timer(1, unit="ms")
    dut.btn_ni.value = 0
    assert await b.report() == "0 0 1 1 0000 0000"
    await Timer(60, unit="ms")
    dut.btn_ni.value = 1
    assert await b.report() == "1 0 1 0 0000 0000"
    await b.command(0, 0)
    await b.command(0, 0)
    assert await b.report() == "2 0 1 0 0000 0000"
    await b.command(800, -200)
    assert await b.report() == "2 0 1 0 0320 FF38"
    await RisingEdge(dut.pump_o)
    t0 = get_sim_time("us")
    await RisingEdge(dut.pump_o)
    assert get_sim_time("us") - t0 == 100
    dut.estop_ni.value = 0
    await Timer(1, unit="ns")
    assert int(dut.pump_o.value) == 0
    assert await b.report() == "0 1 0 0 0000 0000"
    dut.estop_ni.value = 1
    await b.command(0, 0)
    assert await b.report() == "0 1 1 0 0000 0000"
