#pragma once

#include <stdint.h>

#define MT6592_UART0_BASE 0x11002000u
#define MT6592_UART1_BASE 0x11003000u
#define MT6592_UART2_BASE 0x11004000u
#define MT6592_UART3_BASE 0x11005000u

#ifndef MT6592_DEBUG_UART_BASE
#define MT6592_DEBUG_UART_BASE MT6592_UART0_BASE
#endif

#ifndef MT6592_UART_CLOCK_HZ
#define MT6592_UART_CLOCK_HZ 26000000u
#endif

#ifndef MT6592_UART_BAUD
#define MT6592_UART_BAUD 115200u
#endif

void mt6592_uart_init(void);
void mt6592_uart_putc(char c);
void mt6592_uart_puts(const char* s);
void mt6592_uart_put_hex32(uint32_t value);
void mt6592_uart_put_hex64(uint64_t value);
void mt6592_uart_put_dec(uint64_t value);
