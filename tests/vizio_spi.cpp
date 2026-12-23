// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Run the actual Mega sketch on a pseudo-terminal with an emulated SPI NOR.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#define F_CPU 16000000UL
#define __AVR_ATmega2560__
enum { LOW, HIGH, INPUT, OUTPUT, SPI_MODE0, MSBFIRST };
static uint8_t memory[8 << 20];
static bool selected, driving, wel;
static unsigned opcode, address, count;
static unsigned millis() { return 0; }
static void pinMode(int, int) {}

struct SPISettings {
    SPISettings(int clock, int order, int mode) {
        assert(clock == 500000 && order == MSBFIRST && mode == SPI_MODE0);
    }
};

static struct {
    void begin() {}
    void end() {}
    void beginTransaction(SPISettings) { driving = true; }
    void endTransaction() { assert(!selected); driving = false; }
    uint8_t transfer(uint8_t c) {
        assert(driving && selected);
        if (!count++) { opcode = c; return 0; }
        if (opcode == 0x9f) {
            const uint8_t id[] = {0xc2, 0x20, 0x17};
            return count <= 4 ? id[count - 2] : 0xff;
        }
        if (opcode == 0x05) return wel ? 2 : 0;
        if (count <= 4) { address = (address << 8) | c; return 0; }
        assert(address < sizeof(memory));
        if (opcode == 3) return memory[address++];
        if (opcode == 2) {
            assert(wel);
            memory[address++] &= c;
        }
        return 0xff;
    }
} SPI;

static void digitalWrite(int pin, int value) {
    if (pin != 53 || !driving) return;
    if (value == LOW) {
        assert(!selected);
        selected = true;
        count = address = 0;
    } else {
        assert(selected && count);
        selected = false;
        if (opcode == 6) wel = true;
        if (opcode == 4 || opcode == 2) wel = false;
        if (opcode == 0x20 || opcode == 0xd8) {
            unsigned length = opcode == 0x20 ? 4096 : 65536;
            assert(wel && count == 4 && address % length == 0 && address + length <= sizeof(memory));
            memset(memory + address, 0xff, length);
            wel = false;
        }
    }
}

static struct {
    void begin(int baud) { assert(baud == 115200); }
    void setTimeout(int) {}
    int available() { return 1; }
    int read() { int c = getchar(); if (c == EOF) exit(0); return c; }
    size_t readBytes(char *dst, size_t n) { return fread(dst, 1, n, stdin); }
    void write(uint8_t b) { putchar(b); }
    void write(const uint8_t *data, size_t n) { fwrite(data, 1, n, stdout); }
} Serial;

#include "../firmware/vizio-m260va-mx/M260VASPI/M260VASPI.ino"

int main(int argc, char **argv) {
    if (argc == 2) {
        FILE *f = fopen(argv[1], "rb");
        assert(f && fread(memory, 1, sizeof(memory), f) == sizeof(memory));
        fclose(f);
    }
    setup();
    while (true) { loop(); fflush(stdout); }
}
