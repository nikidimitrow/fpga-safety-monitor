// SPDX-License-Identifier: Apache-2.0
//
// The sign of life for the test bench: a frame every 20 ms, the same ten bytes that the
// monitor takes. Runs on the board under test, on a serial port that nothing else uses.
//
//     heartbeat /dev/ttymxc2 [FILE]
//
// FILE may hold two numbers of 16 bits, for example what the board is busy with. They travel
// in the place of v and w, and bench.py notes the last ones before each cut.
//
// It says that Linux runs and can schedule a process, and no more. A product should send
// these frames from the program that matters.

#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    struct termios t;
    int fd = argc > 1 ? open(argv[1], O_RDWR | O_NOCTTY) : -1;
    if (fd < 0 || tcgetattr(fd, &t)) {
        perror(argc > 1 ? argv[1] : "usage: heartbeat DEVICE [FILE]");
        return 1;
    }
    cfmakeraw(&t);
    t.c_cflag &= ~(CSTOPB | CRTSCTS);
    t.c_cflag |= CLOCAL;
    cfsetspeed(&t, B1000000);
    if (tcsetattr(fd, TCSANOW, &t)) {
        perror("1 Mbaud");
        return 1;
    }

    struct timespec due;
    clock_gettime(CLOCK_MONOTONIC, &due);
    for (uint16_t seq = 0;; seq++) {
        int v = 0, w = 0;
        FILE *f = argc > 2 ? fopen(argv[2], "r") : NULL;
        if (f) {
            if (fscanf(f, "%d %d", &v, &w) < 1) v = w = 0;
            fclose(f);
        }
        uint8_t frame[10] = {0xA5, 0x51, seq & 255, seq >> 8, v & 255, v >> 8 & 255,
                             w & 255, w >> 8 & 255};
        uint16_t crc = 0;
        for (int i = 1; i < 8; i++) {
            crc ^= frame[i];
            for (int k = 0; k < 8; k++) crc = crc & 1 ? crc >> 1 ^ 0xA6BC : crc >> 1;
        }
        frame[8] = ~crc & 255;
        frame[9] = ~crc >> 8 & 255;
        if (write(fd, frame, sizeof frame) != sizeof frame) {
            perror("write");
            return 1;
        }
        due.tv_nsec += 20000000;
        if (due.tv_nsec >= 1000000000) {
            due.tv_nsec -= 1000000000;
            due.tv_sec++;
        }
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &due, NULL);
    }
}
