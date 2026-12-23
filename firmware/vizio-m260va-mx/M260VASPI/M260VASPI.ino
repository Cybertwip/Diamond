// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// flashrom serprog v1, SPI only. For a detached chip in a voltage-matched
// fixture. Never wire the 5 V Mega directly to a flash chip or to VGA.
#include <Arduino.h>
#include <SPI.h>
#if !defined(__AVR_ATmega2560__) || F_CPU != 16000000UL
#error Select Arduino Mega 2560 at 16 MHz
#endif

static const uint8_t ACK = 0x06, NAK = 0x15;
static const uint8_t CS = 53;
static bool enabled;
static uint32_t lastRequest;
static uint8_t buffer[1024];

static void releaseBus() {
  if (enabled) {
    SPI.endTransaction();
    SPI.end();
  }
  for (uint8_t pin = 50; pin <= 53; ++pin) {
    pinMode(pin, INPUT);
    digitalWrite(pin, LOW);
  }
  enabled = false;
}

static void enableBus() {
  if (enabled) return;
  digitalWrite(CS, HIGH);
  pinMode(CS, OUTPUT);
  SPI.begin();
  SPI.beginTransaction(SPISettings(500000, MSBFIRST, SPI_MODE0));
  enabled = true;
}

static uint32_t length24(const uint8_t *p) {
  return p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16);
}

static bool receiveBytes(uint8_t *dst, size_t n) {
  return Serial.readBytes((char *)dst, n) == n;
}

static bool transfer() {
  uint8_t lengths[6];
  if (!receiveBytes(lengths, sizeof(lengths))) return false;
  uint32_t tx = length24(lengths), rx = length24(lengths + 3);
  // Buffer the complete request before asserting CS. A partial packet
  // must never become a truncated erase or program instruction.
  if (!enabled || !tx || tx > sizeof(buffer) || rx > sizeof(buffer)) return false;
  if (!receiveBytes(buffer, tx)) return false;
  digitalWrite(CS, LOW);
  for (size_t i = 0; i < tx; ++i) SPI.transfer(buffer[i]);
  for (size_t i = 0; i < rx; ++i) buffer[i] = SPI.transfer(0xff);
  digitalWrite(CS, HIGH);
  Serial.write(ACK);
  Serial.write(buffer, rx);
  return true;
}

void setup() {
  releaseBus();
  Serial.begin(115200);
  Serial.setTimeout(1000);
}

void loop() {
  if (enabled && millis() - lastRequest > 30000UL) releaseBus();
  if (!Serial.available()) return;
  lastRequest = millis();
  static const uint8_t commands[32] = {0x3f, 0x01, 0x2f};
  static const char name[16] = "Diamond M260VA";
  uint8_t arg;
  switch (Serial.read()) {
    case 0x00: Serial.write(ACK); return;
    case 0x01: Serial.write(ACK); Serial.write((uint8_t)1); Serial.write((uint8_t)0); return;
    case 0x02: Serial.write(ACK); Serial.write(commands, sizeof(commands)); return;
    case 0x03: Serial.write(ACK); Serial.write((const uint8_t *)name, sizeof(name)); return;
    case 0x04: Serial.write(ACK); Serial.write((uint8_t)63); Serial.write((uint8_t)0); return;
    case 0x05: Serial.write(ACK); Serial.write((uint8_t)8); return; // SPI
    case 0x08: // maximum write
    case 0x11: // maximum read
      Serial.write(ACK);
      Serial.write((uint8_t)0); Serial.write((uint8_t)4); Serial.write((uint8_t)0);
      return;
    case 0x10: releaseBus(); Serial.write(NAK); Serial.write(ACK); return;
    case 0x12:
      if (!receiveBytes(&arg, 1) || arg != 8) break;
      Serial.write(ACK);
      return;
    case 0x13:
      if (transfer()) return;
      break;
    case 0x15:
      if (!receiveBytes(&arg, 1) || arg > 1) break;
      if (arg) enableBus(); else releaseBus();
      Serial.write(ACK);
      return;
  }
  releaseBus();
  Serial.write(NAK);
}
