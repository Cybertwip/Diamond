// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// M260VA X935 service adapter. See docs/vizio/m260va before wiring.
// USB Serial = host. Serial1 = level-translated TV UART. No arbitrary console.
#include <Arduino.h>
#if !defined(__AVR_ATmega2560__) || F_CPU != 16000000UL
#error Select Arduino Mega 2560 at 16 MHz
#endif

static char request[272];
static uint16_t used;
static bool invalid, connected;
static uint32_t lastCommand, staged;
static uint8_t block, checkedPages;

static void idle() {
  Serial1.end();
  pinMode(18, INPUT);
  pinMode(19, INPUT);
  connected = false;
  block = checkedPages = 0;
  staged = 0;
}

static bool waitFor(const char *marker, uint32_t timeout, bool relay) {
  uint32_t start = millis();
  size_t matched = 0;
  while (millis() - start < timeout) {
    int c = Serial1.read();
    if (c < 0) continue;
    if (relay) Serial.write((uint8_t)c);
    if (c == marker[matched]) {
      if (!marker[++matched]) return true;
    } else {
      matched = c == marker[0] ? 1 : 0;
    }
  }
  return false;
}

static bool boot(bool listenOnly) {
  idle();
  // RX only. Serial1.begin() would briefly enable the 5 V TX driver.
  UCSR1A = _BV(U2X1);
  UBRR1 = 16; // Arduino AVR double-speed divisor for 115200 at 16 MHz
  UCSR1C = _BV(UCSZ11) | _BV(UCSZ10);
  UCSR1B = _BV(RXEN1) | _BV(RXCIE1);
  if (!waitFor("MT5387 Boot Loader v0.1", 60000, false)) return false;
  if (listenOnly) {
    idle();
    return true;
  }
  delay(2);
  UCSR1B |= _BV(TXEN1);
  Serial1.write((uint8_t)27);
  connected = waitFor("DTV>", 3000, false);
  return connected;
}

// X935 echoes printable characters before CR executes the line. Never send
// CR after a lost or different echo, especially on a nor.we operation.
static bool command(const char *text, bool relay) {
  if (Serial1.available()) return false;
  Serial1.print(text);
  uint32_t start = millis();
  for (; *text; ++text) {
    while (!Serial1.available()) {
      if (millis() - start >= 500) return false;
    }
    if (Serial1.read() != *text) return false;
  }
  Serial1.write('\r');
  return waitFor("DTV>", 15000, relay);
}

static int hexByte(const char *p) {
  int value = 0;
  for (uint8_t i = 0; i < 2; ++i) {
    char c = p[i];
    if (c >= '0' && c <= '9') value = value * 16 + c - '0';
    else if (c >= 'a' && c <= 'f') value = value * 16 + c - 'a' + 10;
    else return -1;
  }
  return value;
}

// The inactive P935 destination holds separate read and write buffers.
// The host compares a complete dump of the staged block before committing.
static bool loadChunk(const char *p) {
  if (!block || staged >= 65536UL || strlen(p) != 261 || p[4] != ' ') return false;
  if (hexByte(p) != (int)(staged >> 8) || hexByte(p + 2) != (int)(staged & 255)) return false;
  p += 5;
  for (uint8_t i = 0; i < 32; ++i) {
    uint32_t word = 0;
    for (uint8_t j = 0; j < 4; ++j, p += 2) {
      int b = hexByte(p);
      if (b < 0) return false;
      word |= (uint32_t)b << (8 * j);
    }
    char line[32];
    snprintf(line, sizeof(line), "w 0x%08lx 0x%08lx", 0x20000UL + staged, (unsigned long)word);
    if (!command(line, false)) return false;
    staged += 4;
  }
  return true;
}

static bool runRequest(const char *s) {
  if (!strcmp(s, "LISTEN")) return boot(true);
  if (!strcmp(s, "BOOT")) return boot(false);
  if (!connected) return false;
  if (!strcmp(s, "CODE")) return command("r 0x00d01000 0x1000", true);
  if (!strcmp(s, "MAP")) return command("nor.em", true);
  if (!strncmp(s, "LOAD ", 5)) return loadChunk(s + 5);
  char line[52];
  if (strlen(s) == 8 && !strncmp(s, "FETCH ", 6)) {
    int index = hexByte(s + 6);
    if (index < 0 || index >= 128 || block) return false;
    snprintf(line, sizeof(line), "nor.r 0x%02x0000 0x10000 0x10000", (unsigned)index);
    return command(line, true);
  }
  if (strlen(s) == 7 && !strncmp(s, "DUMP ", 5)) {
    int page = hexByte(s + 5);
    if (page < 0x10 || page >= 0x30) return false;
    if (block) {
      if (staged != 65536UL || page != 0x20 + checkedPages) return false;
      ++checkedPages;
    } else if (page >= 0x20) return false;
    snprintf(line, sizeof(line), "r 0x%02x000 0x1000", (unsigned)page);
    return command(line, true);
  }
  if (strlen(s) == 8 && !strncmp(s, "BEGIN ", 6)) {
    int index = hexByte(s + 6);
    if (block || index < 3 || index >= 0x5e) return false;
    block = index;
    staged = checkedPages = 0;
    return true;
  }
  if (strlen(s) == 10 && !strncmp(s, "BURN ", 5) && s[7] == ' ') {
    if (block < 3 || block >= 0x5e || staged != 65536UL || checkedPages != 16 ||
        hexByte(s + 5) != block || hexByte(s + 8) != (block ^ 0xff)) return false;
    snprintf(line, sizeof(line), "nor.we 0x%02x0000 0x20000 0x10000", (unsigned)block);
    block = 0; // never repeat a write on a missing acknowledgment
    return command(line, true);
  }
  return false;
}

void setup() {
  Serial.begin(115200);
  idle();
}

void loop() {
  if ((connected || used || invalid) && millis() - lastCommand > 30000UL) {
    idle();
    used = 0;
    invalid = false;
  }
  if (!Serial.available()) return;
  int c = Serial.read();
  lastCommand = millis();
  if (c != '\n') {
    if (c < 32 || c > 126 || used >= sizeof(request) - 1) invalid = true;
    else request[used++] = (char)c;
    return;
  }
  request[used] = 0;
  if (!invalid && !strcmp(request, "HELLO")) {
    idle();
    Serial.println(F("VZ1 MEGA2560"));
  } else if (!invalid && runRequest(request)) {
    Serial.print(F("\nOK\n"));
  } else {
    idle();
    Serial.print(F("\nERROR\n"));
  }
  lastCommand = millis();
  invalid = false;
  used = 0;
}
