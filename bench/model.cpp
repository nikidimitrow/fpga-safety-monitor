// SPDX-License-Identifier: Apache-2.0
//
// bench_model: the RTL of bench_top, compiled by Verilator, running in real time behind a
// serial port, with a model of a board under test at its pins. For trying bench.py without
// hardware: see "Without hardware" in bench/README.md.
//
//     build/bench_model [ATTEMPTS]        prints the name of its serial port
//
// The 3.3 V of the model follow its supply, up after 8 ms and down after 30 ms. 250 ms after
// they came, its program starts: build/heartbeat, the real one. With ATTEMPTS the model has a
// boot loader that gives up after so many starts in a row that did not get that far.
//
// The clock is 2 MHz and both serial lines run at 200 kbaud, so that one core can keep up.
// The RTL counts in microseconds, so a millisecond is still a millisecond.

#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include <cstdio>
#include <deque>
#include <string>

#include "Vbench_top.h"
#include "verilated.h"

static constexpr int64_t CLK_HZ = 2'000'000, NS_PER_CLK = 1'000'000'000 / CLK_HZ;
static constexpr int CLKS_PER_BIT = 10;
static constexpr int64_t MS = CLK_HZ / 1000;      // clock cycles in a millisecond
static constexpr int64_t RAIL_UP = 8 * MS, RAIL_DOWN = 30 * MS, BOOT = 250 * MS;

static int64_t now_ns() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return int64_t(t.tv_sec) * 1'000'000'000 + t.tv_nsec;
}

static int open_port(std::string &name) {
    const int port = posix_openpt(O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (port < 0 || grantpt(port) || unlockpt(port)) { perror("pty"); exit(1); }
    name = ptsname(port);
    const int keep_open = open(name.c_str(), O_RDWR | O_NOCTTY);
    termios raw;
    tcgetattr(keep_open, &raw);
    cfmakeraw(&raw);
    tcsetattr(keep_open, TCSANOW, &raw);
    return port;
}

struct Sender {                                   // bytes in, 8N1 out
    std::deque<uint8_t> bytes;
    unsigned shift = 0;
    int bits = 0, clk = 0, level = 1;
    void step() {
        if (clk == 0) {
            if (bits == 0 && !bytes.empty()) {
                shift = (1u << 9) | (unsigned(bytes.front()) << 1);   // stop, data, start
                bytes.pop_front();
                bits = 10;
            }
            level = bits ? (shift & 1) : 1;
            if (bits) { shift >>= 1; bits--; clk = CLKS_PER_BIT; }
        }
        if (clk) clk--;
    }
    void take(int fd) {
        uint8_t buf[256];
        const ssize_t n = read(fd, buf, sizeof buf);
        for (ssize_t i = 0; i < n; i++) bytes.push_back(buf[i]);
    }
};

struct Receiver {                                 // 8N1 in, bytes out
    int bit = -1, clk = 0;
    unsigned shift = 0;
    void step(int level, std::string &out) {
        if (bit < 0) {
            if (!level) { bit = 0; clk = CLKS_PER_BIT / 2; shift = 0; }
        } else if (--clk == 0) {
            clk = CLKS_PER_BIT;
            if (bit >= 1 && bit <= 8) shift |= unsigned(level) << (bit - 1);
            if (bit == 9) { out += char(shift); bit = -1; } else bit++;
        }
    }
};

int main(int argc, char **argv) {
    const int attempts = argc > 1 ? atoi(argv[1]) : 0;
    const std::string self = argv[0], heartbeat = self.substr(0, self.rfind('/') + 1) + "heartbeat";
    if (access(heartbeat.c_str(), X_OK)) { perror(heartbeat.c_str()); return 1; }
    signal(SIGCHLD, SIG_IGN);

    std::string pc_name, board_name;
    const int pc = open_port(pc_name), board = open_port(board_name);
    printf("%s\n", pc_name.c_str());
    fflush(stdout);

    VerilatedContext ctx;
    Vbench_top dut{&ctx};
    dut.rail_i = 0;
    Sender from_pc, from_board;
    Receiver to_pc;

    int64_t cycle = 0, since = 0, started = 0;    // since: the rail differs from the supply
    int left = attempts;
    bool dead = false;
    pid_t program = 0;
    auto stop_program = [&] {
        if (program) kill(program, SIGKILL);
        program = 0;
        from_board = Sender{};
    };

    int64_t t0 = now_ns();
    for (;;) {
        // When this machine pauses, the simulated clock pauses too instead of catching up.
        const int64_t late = now_ns() - (t0 + cycle * NS_PER_CLK);
        if (late > 5 * MS * NS_PER_CLK) t0 += late;

        from_pc.take(pc);
        from_board.take(board);
        if (!program) from_board.bytes.clear();
        std::string report;

        for (int64_t i = 0; i < MS; i++, cycle++) {
            since = (dut.power_o != dut.rail_i) ? since + 1 : 0;
            if (since == (dut.power_o ? RAIL_UP : RAIL_DOWN)) {
                dut.rail_i = dut.power_o;
                started = cycle;
                if (!dut.rail_i) stop_program();
                else if (attempts) dead = left-- <= 0;
            }
            if (dut.reset_o) { stop_program(); started = cycle; }
            if (dut.rail_i && !program && !dead && cycle - started >= BOOT) {
                left = attempts;
                program = fork();
                if (program == 0) {
                    prctl(PR_SET_PDEATHSIG, SIGKILL);
                    execl(heartbeat.c_str(), "heartbeat", board_name.c_str(), nullptr);
                    _exit(1);
                }
            }
            from_pc.step();
            from_board.step();
            dut.uart_rx_i = from_pc.level;
            dut.frames_i = dut.rail_i && from_board.level;
            dut.clk_i = 0; dut.eval();
            dut.clk_i = 1; dut.eval();
            to_pc.step(dut.uart_tx_o, report);
        }
        if (!report.empty() && write(pc, report.data(), report.size()) < 0) {}  // nobody reads

        const int64_t due = t0 + cycle * NS_PER_CLK;
        const timespec wake{time_t(due / 1'000'000'000), long(due % 1'000'000'000)};
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &wake, nullptr);
    }
}
