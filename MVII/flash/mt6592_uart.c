#include "mt6592_uart.h"

enum {
    UART_RBR = 0x00,
    UART_THR = 0x00,
    UART_DLL = 0x00,
    UART_IER = 0x04,
    UART_DLH = 0x04,
    UART_FCR = 0x08,
    UART_LCR = 0x0c,
    UART_LSR = 0x14,
};

static volatile uint32_t* uart_reg(uint32_t offset) {
    return (volatile uint32_t*)(uintptr_t)(MT6592_DEBUG_UART_BASE + offset);
}

static void uart_write(uint32_t offset, uint32_t value) {
    *uart_reg(offset) = value;
}

static uint32_t uart_read(uint32_t offset) {
    return *uart_reg(offset);
}

void mt6592_uart_init(void) {
    const uint32_t divisor = MT6592_UART_CLOCK_HZ / (16u * MT6592_UART_BAUD);

    uart_write(UART_IER, 0x00);
    uart_write(UART_LCR, 0x80);
    uart_write(UART_DLL, divisor & 0xffu);
    uart_write(UART_DLH, (divisor >> 8) & 0xffu);
    uart_write(UART_LCR, 0x03);
    uart_write(UART_FCR, 0x47);
}

void mt6592_uart_putc(char c) {
    if (c == '\n') {
        mt6592_uart_putc('\r');
    }
    /* Debug output must not block boot if the UART clock is gated. */
    for (uint32_t i = 0; i < 10000u; ++i) {
        if ((uart_read(UART_LSR) & (1u << 5)) != 0) {
            uart_write(UART_THR, (uint32_t)(uint8_t)c);
            return;
        }
    }
}

void mt6592_uart_puts(const char* s) {
    if (!s) return;
    while (*s) {
        mt6592_uart_putc(*s++);
    }
}

void mt6592_uart_put_hex32(uint32_t value) {
    static const char digits[] = "0123456789abcdef";
    mt6592_uart_puts("0x");
    for (int shift = 28; shift >= 0; shift -= 4) {
        mt6592_uart_putc(digits[(value >> (uint32_t)shift) & 0xfu]);
    }
}

void mt6592_uart_put_hex64(uint64_t value) {
    static const char digits[] = "0123456789abcdef";
    mt6592_uart_puts("0x");
    for (int shift = 60; shift >= 0; shift -= 4) {
        mt6592_uart_putc(digits[(value >> (uint32_t)shift) & 0xfu]);
    }
}

void mt6592_uart_put_dec(uint64_t value) {
    static const uint64_t powers[] = {
        10000000000000000000ull,
        1000000000000000000ull,
        100000000000000000ull,
        10000000000000000ull,
        1000000000000000ull,
        100000000000000ull,
        10000000000000ull,
        1000000000000ull,
        100000000000ull,
        10000000000ull,
        1000000000ull,
        100000000ull,
        10000000ull,
        1000000ull,
        100000ull,
        10000ull,
        1000ull,
        100ull,
        10ull,
        1ull,
    };
    int started = 0;
    for (uint32_t i = 0; i < sizeof(powers) / sizeof(powers[0]); ++i) {
        uint8_t digit = 0;
        while (value >= powers[i]) {
            value -= powers[i];
            ++digit;
        }
        if (digit != 0 || started || i + 1u == sizeof(powers) / sizeof(powers[0])) {
            started = 1;
            mt6592_uart_putc((char)('0' + digit));
        }
    }
}
