/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Production LK key sampling against anonymous process memory, never MMIO. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

int lk_splash_keys_init(void);
int lk_boot_volume_sample(void);
int lk_boot_brom_request(void);
static unsigned clock_value, read_error, write_error, reset_calls;
int mt6592_pwrap_read(uint32_t reg, uint32_t *value)
{
    assert(reg == 0x40); *value = clock_value; return read_error ? -1 : 0;
}
int mt6592_pwrap_write(uint32_t reg, uint32_t value)
{
    assert(reg == 0x40);
    if (write_error) return -1;
    clock_value = value; return 0;
}
int lk_reboot_to_brom(void) { ++reset_calls; return -2; }

static void keys(unsigned low, unsigned high)
{
    *(volatile uint16_t *)0x10011004u = (uint16_t)~low;
    *(volatile uint16_t *)0x10011008u = (uint16_t)~high;
}

int main(void)
{
    void *memory = mmap((void *)0x10000000u, 0x20000u,
        PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
    if (memory == MAP_FAILED) { perror("anonymous register fixture"); return 1; }
    assert(memory == (void *)0x10000000u);
    memset(memory, 0, 0x20000u);
    const unsigned up = 1u << 12, down = 1u << 11;
#ifdef MVII_J36_LK_JD9365
    assert(lk_splash_keys_init() == 1);
    keys(0, 0); assert(lk_boot_volume_sample() == 0);
    keys(0, up); assert(lk_boot_volume_sample() == 1);
    keys(0, down); assert(lk_boot_volume_sample() == 2);
    keys(0, up | down); assert(lk_boot_volume_sample() == 3);
    keys(1u << 12, up | down); assert(lk_boot_volume_sample() == 7);
    keys(0, up | down | (1u << 14)); assert(lk_boot_volume_sample() == 7);
    keys(0xffffu, 0xffffu); assert(lk_boot_volume_sample() == 7);
    keys(0, up | down | 1u); assert(lk_boot_volume_sample() == 3);
    read_error = 1; assert(lk_splash_keys_init() == 0); read_error = 0;
    clock_value = 1; write_error = 1; assert(lk_splash_keys_init() == 0);
    write_error = 0; assert(lk_splash_keys_init() == 1 && clock_value == 0);
    assert(lk_boot_brom_request() == -2 && reset_calls == 1);
    puts("native LK sampler: both volume keys, ghost rejection, clock errors, reset routing passed");
#else
    keys(0, up | down);
    assert(lk_splash_keys_init() == 0 && lk_boot_volume_sample() == -1);
    assert(lk_boot_brom_request() == -1 && reset_calls == 0);
    puts("unsupported LK board: sampler and reset stay unavailable");
#endif
    assert(munmap(memory, 0x20000u) == 0);
    return 0;
}
