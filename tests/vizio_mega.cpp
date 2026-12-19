// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Run the production sketch between a host pipe and a simulated X935 console.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <string>

#define __AVR_ATmega2560__
#define F_CPU 16000000UL
#define F(s) (s)
#define _BV(n) (1 << (n))
enum { INPUT, U2X1, UCSZ11, UCSZ10, RXEN1, RXCIE1, TXEN1 };
int UCSR1A, UCSR1B, UCSR1C, UBRR1;
uint32_t millis() { static uint32_t t; return t++; }
void delay(int) {}
void pinMode(int, int) {}

static unsigned nor[128][16384], scratch[2][16384], code[1024];
static std::string fault;

struct Port {
    std::string input;
    size_t pos = 0;
    void begin(int baud) { assert(baud == 115200); }
    int available() { return pos < input.size(); }
    int read() { return available() ? input[pos++] : -1; }
    void write(uint8_t c) { putchar(c); }
    void print(const char *s) { fputs(s, stdout); }
    void println(const char *s) { puts(s); }
} Serial;

struct Console : Port {
    std::string line;
    bool badEcho = false;

    void end() {
        UCSR1B = 0;
        pos = 0;
        input = "MT5387 Boot Loader v0.1";
    }

    void print(const char *s) {
        assert(UCSR1B & _BV(TXEN1));
        line = s;
        badEcho = fault == "echo" && line.find("nor.we ") == 0;
        pos = 0;
        input = badEcho ? "?" : line;
    }

    void write(uint8_t c) {
        assert(UCSR1B & _BV(TXEN1));
        assert(!available() && !badEcho);
        pos = 0;
        input = "\r\n";
        if (c == 27) {
            assert(UBRR1 == 16);
        } else {
            assert(c == '\r');
            execute();
            input += "\r\n";
        }
        input += "DTV>";
    }

    void execute() {
        unsigned a, b, n;
        char row[100];
        if (line == "nor.em") {
            for (unsigned i = 0; i < 128; ++i) {
                snprintf(row, sizeof row, "%02u: 0x%08x - 0x%08x\r\n", i, i << 16, ((i+1) << 16)-1);
                input += row;
            }
            input += "Total NorFlash size is 0x00800000(8 MB)";
        } else if (sscanf(line.c_str(), "nor.r %x %x %x", &a, &b, &n) == 3) {
            assert(a < 0x800000 && !(a & 65535) && b == 0x10000 && n == 65536);
            memcpy(scratch[0], nor[a >> 16], n);
            input += "NorFlash read successfully.";
        } else if (sscanf(line.c_str(), "r %x %x", &a, &n) == 2) {
            assert(n == 4096 && !(a & 4095));
            assert(a == 0xd01000 || (a >= 0x10000 && a < 0x30000));
            unsigned *p = a == 0xd01000 ? code : scratch[(a >> 16)-1] + (a & 65535)/4;
            for (unsigned i = 0; i < n; i += 16, p += 4) {
                snprintf(row, sizeof row, "0x%08X | %08X %08X %08X %08X\r\n",
                         a+i, p[0], p[1], p[2], p[3]);
                input += row;
            }
        } else if (sscanf(line.c_str(), "w %x %x", &a, &b) == 2) {
            assert(a >= 0x20000 && a < 0x30000 && !(a & 3));
            scratch[1][(a & 65535)/4] = b ^ (fault == "stage");
        } else if (sscanf(line.c_str(), "nor.we %x %x %x", &a, &b, &n) == 3) {
            assert(a >= 0x30000 && a < 0x5e0000 && !(a & 65535) && b == 0x20000 && n == 65536);
            assert(fault != "stage");
            memcpy(nor[a >> 16], scratch[1], n);
            if (fault == "readback") nor[a >> 16][0] ^= 1;
            input += "0x00020000 - 0x0002ffff ... writing done\r\nNorFlash wrnoe successfully.";
        } else {
            assert(false);
        }
    }
} Serial1;

#include "../firmware/vizio-m260va-mx/M260VA/M260VA.ino"

int main(int argc, char **argv) {
    if (argc > 1) fault = argv[1];
    setup();
    while (std::getline(std::cin, Serial.input)) {
        Serial.input += '\n';
        Serial.pos = 0;
        while (Serial.available()) loop();
        if (Serial.input == "LISTEN\n" || Serial.input == "HELLO\n")
            assert(!(UCSR1B & _BV(TXEN1)));
        fflush(stdout);
    }
}
