// SPDX-License-Identifier: Apache-2.0
//
// How many damaged frames does a CRC-16 let through at this frame length?
//
// The frame protects 56 bits (Data ID, counter, v, w) with 16 CRC bits, so a
// codeword has 72 bits. A CRC is linear: an error pattern goes unnoticed exactly
// when the syndromes of its flipped bits cancel out. This program tries every
// pattern of 1 to 6 flipped bits and counts those that do.
//
//     cc -O3 -o crc_distance crc_distance.c && ./crc_distance

#include <stdint.h>
#include <stdio.h>

enum { DATA = 56, BITS = DATA + 16 };

static uint16_t syn[BITS];

static void syndromes(uint16_t poly) {
    uint16_t r = 1;                       // x^0, the last CRC bit
    for (int i = 0; i < BITS; i++) {      // bit i stands for x^i
        syn[i] = r;
        r = (uint16_t)((r << 1) ^ ((r & 0x8000) ? poly : 0));
    }
}

static uint64_t undetected(int left, int from, uint16_t acc) {
    uint64_t n = 0;
    if (left == 1) {
        for (int i = from; i < BITS; i++) n += (syn[i] == acc);
        return n;
    }
    for (int i = from; i <= BITS - left; i++) n += undetected(left - 1, i + 1, acc ^ syn[i]);
    return n;
}

static uint64_t choose(int n, int k) {
    uint64_t r = 1;
    for (int i = 1; i <= k; i++) r = r * (uint64_t)(n - k + i) / (uint64_t)i;
    return r;
}

int main(void) {
    static const struct { const char *name; uint16_t poly; } crc[] = {
        {"0x1021 (CCITT)", 0x1021}, {"0x8005 (Modbus, USB)", 0x8005}, {"0x3D65 (DNP)", 0x3D65}};
    printf("Undetected error patterns in a %d-bit codeword (%d data + 16 CRC)\n\n", BITS, DATA);
    printf("%-14s", "flipped bits");
    for (int c = 0; c < 3; c++) printf("%24s", crc[c].name);
    printf("%18s\n", "all patterns");
    for (int w = 1; w <= 6; w++) {
        printf("%-14d", w);
        for (int c = 0; c < 3; c++) {
            syndromes(crc[c].poly);
            printf("%24llu", (unsigned long long)undetected(w, 0, 0));
        }
        printf("%18llu\n", (unsigned long long)choose(BITS, w));
    }
    return 0;
}
