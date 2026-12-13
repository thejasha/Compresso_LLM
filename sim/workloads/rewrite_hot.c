/* Rewrite-heavy SE-mode workload for gem5 writeback traces (#17).
 *
 * Touches the same cache-line-aligned buffer many times with patterns that
 * change compressibility (zeros -> patterned -> pseudo-random) so the same
 * physical lines are written back more than once. That is what the dynamic
 * Compresso model needs to see overflows.
 *
 * Buffer is larger than the default L2 (64 KiB) so dirty lines spill to DRAM.
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum {
    NUM_LINES = 2048, /* 2048 * 64 = 128 KiB > 64 KiB L2 */
    LINE_BYTES = 64,
    NUM_PASSES = 6
};

static uint8_t buf[NUM_LINES * LINE_BYTES] __attribute__((aligned(64)));

static void fill_zeros(void) {
    memset(buf, 0, sizeof(buf));
}

/* Highly compressible: same 2-byte pattern in every line. */
static void fill_pattern(uint8_t stamp) {
    for (int line = 0; line < NUM_LINES; line++) {
        uint8_t *p = buf + line * LINE_BYTES;
        for (int i = 0; i < LINE_BYTES; i += 2) {
            p[i] = stamp;
            p[i + 1] = (uint8_t)(stamp + 1);
        }
    }
}

/* Low-compressibility: per-byte LCG mix, different each pass. */
static void fill_noise(uint32_t seed) {
    uint32_t x = seed ? seed : 1u;
    for (int i = 0; i < NUM_LINES * LINE_BYTES; i++) {
        x = x * 1664525u + 1013904223u;
        buf[i] = (uint8_t)(x >> 24);
    }
}

int main(void) {
    for (int pass = 0; pass < NUM_PASSES; pass++) {
        switch (pass % 3) {
        case 0:
            fill_zeros();
            break;
        case 1:
            fill_pattern((uint8_t)(0x10 + pass));
            break;
        default:
            fill_noise(0xC0FFEEu + (uint32_t)pass * 17u);
            break;
        }
        /* Keep the compiler from deleting the stores. */
        volatile uint8_t sink = buf[pass % (NUM_LINES * LINE_BYTES)];
        (void)sink;
    }

    printf("rewrite_hot: %d lines x %d B, %d passes\n", NUM_LINES, LINE_BYTES,
           NUM_PASSES);
    return 0;
}
