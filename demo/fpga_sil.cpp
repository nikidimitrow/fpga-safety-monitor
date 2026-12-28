// SPDX-License-Identifier: Apache-2.0
//
// fpga_sil: the monitor's RTL, compiled by Verilator, running in real time behind a
// serial port. To the bridge it looks like the FPGA board; the only differences are
// a 1 MHz clock and 100 kbaud, so that one laptop core can keep up. The timers are
// set in milliseconds in the RTL, so 100 ms is still 100 ms.
//
// Prints the name of the serial port, then one JSON line whenever an output changes,
// stamped with CLOCK_MONOTONIC. Reads the operator's commands from stdin:
//     press MS      push the reset button for MS milliseconds
//     estop 0|1     open or close the E-stop loop
//     quit

#include <fcntl.h>
#include <poll.h>
#include <stdlib.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>

#include "Vsafety_monitor.h"
#include "verilated.h"

static constexpr int64_t CLK_HZ = 1'000'000, NS_PER_CLK = 1'000'000'000 / CLK_HZ;
static constexpr int CLKS_PER_BIT = 10;
static constexpr int64_t SLICE = CLK_HZ / 1000;   // clock cycles per real millisecond

static int64_t now_ns() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return int64_t(t.tv_sec) * 1'000'000'000 + t.tv_nsec;
}

int main() {
    const int port = posix_openpt(O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (port < 0 || grantpt(port) || unlockpt(port)) { perror("pty"); return 1; }
    const int keep_open = open(ptsname(port), O_RDWR | O_NOCTTY);
    termios raw;
    tcgetattr(keep_open, &raw);
    cfmakeraw(&raw);
    tcsetattr(keep_open, TCSANOW, &raw);
    fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
    setvbuf(stdout, nullptr, _IOLBF, 0);
    printf("{\"port\": \"%s\"}\n", ptsname(port));

    VerilatedContext ctx;
    Vsafety_monitor dut{&ctx};
    dut.rst_ni = 0;
    dut.uart_rx_i = 1;
    dut.estop_ni = 1;
    dut.reset_btn_i = 0;

    std::deque<uint8_t> line;            // bytes on their way through the UART
    unsigned shift = 0;
    int bits_left = 0, bit_clk = 0;
    int64_t cycle = 0, release_at = -1, worst_pause = 0;
    int last_state = -1, last_torque = -1, last_v = 0, last_w = 0;
    std::string cmd;
    int64_t t0 = now_ns();

    for (;;) {
        // When this machine pauses, the simulated clock pauses too instead of catching up.
        // The monitor can look slower here than it is, but never more than 1 ms faster.
        const int64_t late = now_ns() - (t0 + cycle * NS_PER_CLK);
        if (late > SLICE * NS_PER_CLK) {
            t0 += late;
            if (late > worst_pause) worst_pause = late;
        }

        uint8_t buf[256];
        const ssize_t n = read(port, buf, sizeof buf);
        for (ssize_t i = 0; i < n; i++) line.push_back(buf[i]);

        char c;
        while (read(STDIN_FILENO, &c, 1) == 1) {
            if (c != '\n') { cmd += c; continue; }
            if (cmd.rfind("press ", 0) == 0) {
                dut.reset_btn_i = 1;
                release_at = cycle + atoll(cmd.c_str() + 6) * SLICE;
            } else if (cmd.rfind("estop ", 0) == 0) {
                dut.estop_ni = cmd[6] == '1';
            } else if (cmd == "quit") {
                printf("{\"worst_pause_ms\": %.2f}\n", double(worst_pause) / 1e6);
                return 0;
            }
            cmd.clear();
        }

        for (int64_t i = 0; i < SLICE; i++, cycle++) {
            if (cycle == 10) dut.rst_ni = 1;
            if (cycle == release_at) dut.reset_btn_i = 0;
            if (bit_clk == 0) {
                if (bits_left == 0 && !line.empty()) {
                    shift = (1u << 9) | (unsigned(line.front()) << 1);   // stop, data, start
                    line.pop_front();
                    bits_left = 10;
                }
                dut.uart_rx_i = bits_left ? (shift & 1) : 1;
                if (bits_left) { shift >>= 1; bits_left--; bit_clk = CLKS_PER_BIT; }
            }
            if (bit_clk) bit_clk--;
            dut.clk_i = 0; dut.eval();
            dut.clk_i = 1; dut.eval();
            const int v = int16_t(dut.v_o), w = int16_t(dut.w_o);
            if (dut.state_o != last_state || dut.torque_ok_o != last_torque || v != last_v || w != last_w) {
                last_state = dut.state_o;
                last_torque = dut.torque_ok_o;
                last_v = v;
                last_w = w;
                printf("{\"t\": %.6f, \"state\": %d, \"torque\": %d, \"fault\": %d, \"v\": %d, \"w\": %d}\n",
                       double(t0 + cycle * NS_PER_CLK) / 1e9, last_state, last_torque,
                       int(dut.fault_o), v, w);
            }
        }

        const int64_t due = t0 + cycle * NS_PER_CLK;
        const timespec wake{time_t(due / 1'000'000'000), long(due % 1'000'000'000)};
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &wake, nullptr);
    }
}
