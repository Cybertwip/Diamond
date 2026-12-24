// Mega 2560 only. Each Ax -- 1 kOhm (or two 470 ohm in series)
// -- 0.47 or 1 uF nonpolar film (25 or 50 V rating) -- GND.
// The resistor is mandatory for BOTH charge and discharge. No external supply.
#include <Arduino.h>
#include <string.h>
#ifdef __AVR__
#include <util/atomic.h>
#include <util/delay_basic.h>
#endif

#if !defined(__AVR_ATmega2560__) || F_CPU != 16000000UL
#error "Select Arduino Mega 2560 at 16 MHz"
#endif

const uint8_t pins[] = { A0, A1, A2, A3, A4, A5, A6, A7,
                         A8, A9, A10, A11, A12, A13, A14, A15 };
const uint8_t MIN_CELLS = 4, MAX_CELLS = sizeof(pins) / sizeof(pins[0]);
uint8_t cells = 0;
const uint8_t VERIFY_RETRIES = 2;
uint32_t lastRefresh;
int8_t fault = -1;
bool faultWriting;
uint16_t faultRaw, faultGoal;
bool active = false;
uint32_t chargePulses = 0; // Weak pull-up gates since the last INIT.

// At 14 counts, 64 centers fit with +/-2 write and +/-6 read windows.
// All targets stay inside codes 51..973. The default remains 61.
const uint16_t LOW_CODE = 51, SPAN = 922, MIN_STEP = SPAN / 63;
uint16_t spacing = 61;
uint8_t bits = 4;
uint8_t margin = 24, tolerance = 7;

void discharge(uint8_t first) {
  for (uint8_t i = first; i < cells; ++i) {
    digitalWrite(pins[i], LOW);
    pinMode(pins[i], OUTPUT);
    delay(7);
    pinMode(pins[i], INPUT);
  }
}

bool configure(const char *arg) {
  uint16_t step = 0;
  while (*arg >= '0' && *arg <= '9') {
    step = step * 10 + (*arg++ - '0');
    if (step > SPAN) return false;
  }
  if (step < MIN_STEP) return false;
  uint8_t count = MAX_CELLS; // INIT <step> retains the full-bank default
  if (*arg) {
    if (*arg++ != ' ') return false;
    count = 0;
    for (; *arg; ++arg) {
      if (*arg < '0' || *arg > '9') return false;
      count = count * 10 + (*arg - '0');
      if (count > MAX_CELLS) return false;
    }
    if (count < MIN_CELLS) return false;
  }
  // Validate both fields before touching any pins. Retire old cells once.
  discharge(count);
  cells = count;
  spacing = step;
  bits = 0;
  for (uint16_t levels = 1 + SPAN / step; levels > 1; levels >>= 1) ++bits;
  tolerance = step >= 42 ? 7 : step / 6;
  margin = step >= 49 ? 24 : (step - 1) / 2;
  return true;
}

uint16_t target(uint8_t value) {
  return LOW_CODE + spacing * value;
}

uint8_t decode(uint16_t adc) {
  if (adc <= LOW_CODE) return 0;
  uint8_t highest = (1U << bits) - 1;
  if (adc >= target(highest)) return highest;
  return (adc - LOW_CODE + spacing / 2) / spacing;
}

uint16_t measure(uint8_t i) {
  const uint8_t pin = pins[i];
  analogRead(pin); // discard the first conversion after channel changes
  // Median of three. A single spike must not decide which level to regenerate.
  const uint16_t a = analogRead(pin);
  const uint16_t b = analogRead(pin);
  const uint16_t c = analogRead(pin);
  const uint16_t lo = a < b ? a : b;
  const uint16_t hi = a > b ? a : b;
  return c < lo ? lo : (c > hi ? hi : c);
}

bool cellFault(uint8_t i, bool writing, uint16_t raw, uint16_t goal) {
  fault = i;
  faultWriting = writing;
  faultRaw = raw;
  faultGoal = goal;
  active = false;
  return false;
}

#ifdef __AVR__
// A0..A15 are also digital pins D54..D69. Keep DDR low throughout.
// PORT=1 enables the weak pull-up, PORT=0 releases the pin. A driven
// LOW phase would discharge the capacitor. Preserve all other port bits.
// ST Z takes 2 clocks on ATmega2560, DEC 1, taken BRNE 2. At 16 MHz,
// three gates per 64 clocks average 750 kHz (21, 22, 21 clocks).
// Caller limits each burst to 16 groups, about 64 us without interrupts.
void chargeBurst(uint8_t pin, uint8_t groups) {
  volatile uint8_t *port = portOutputRegister(digitalPinToPort(pin));
  uint8_t mask = digitalPinToBitMask(pin);
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    const uint8_t off = *port & ~mask;
    const uint8_t on = off | mask;
    asm volatile(
      "1: st Z, %[on]   \n\t.rept 9\n\tnop\n\t.endr\n\t"
      "   st Z, %[off]  \n\t.rept 8\n\tnop\n\t.endr\n\t"
      "   st Z, %[on]   \n\t.rept 9\n\tnop\n\t.endr\n\t"
      "   st Z, %[off]  \n\t.rept 9\n\tnop\n\t.endr\n\t"
      "   st Z, %[on]   \n\t.rept 8\n\tnop\n\t.endr\n\t"
      "   st Z, %[off]  \n\t.rept 6\n\tnop\n\t.endr\n\t"
      "   dec %[n]      \n\tbrne 1b"
      : [n] "+&r" (groups)
      : "z" (port), [on] "r" (on), [off] "r" (off)
      : "memory", "cc");
  }
}

// pinMode(INPUT) can take longer than a whole correction pulse on a
// 0.47 uF branch. Only use this for short pulses with the rail preselected.
void shortPulse(uint8_t pin, uint16_t us) {
  volatile uint8_t *ddr = portModeRegister(digitalPinToPort(pin));
  uint8_t mask = digitalPinToBitMask(pin);
  // Four cycles per iteration at 16 MHz. Always run at least 1 us.
  uint16_t ticks = us ? us * 4 : 4;
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    uint8_t inputs = *ddr;
    *ddr = inputs | mask;
    _delay_loop_2(ticks);
    *ddr = inputs;
  }
  digitalWrite(pin, LOW); // disable the pull-up while still an input
}
#endif

// Only one pin drives at a time. Return to high impedance before every measurement.
// Use the observed distance to the driving rail for the next RC pulse.
bool writeCell(uint8_t i, uint8_t value, int raw, bool allowBurst) {
  const int goal = target(value);
  uint8_t pin = pins[i];
  uint32_t scaleUs = 900;
  int previousError = 0;
  for (uint8_t pulses = 0; ; ++pulses) {
    int error = goal - raw;
    // Only INIT and explicit writes spend the extra conversion time.
    // Use at most one weak burst near the target. Never rely on the
    // pull-up value or on resolving one gate. Remeasure before deciding
    // whether the ordinary series-limited drive is still needed.
    if (allowBurst && pulses < 24 && error > 0 && error <= tolerance + 2 &&
        (pulses || error > tolerance)) {
      // 2 us on per group. Budget for the fastest supported RC branch
      // with a 20k internal pull-up and a 0.47 uF (-10%) capacitor.
      uint16_t groups = 4000UL * error / (1024 - raw);
      if (groups > 16) groups = 16;
      chargeBurst(pin, groups);
      chargePulses += 3 * groups;
      allowBurst = false;
      raw = measure(i);
      continue;
    }
    if (abs(error) <= tolerance) return true;
    if (pulses == 24) return cellFault(i, true, raw, goal);
    // A fast cell can oscillate around the target with the 1 uF timing.
    // After crossing it, use a scale just below the nominal 442 us RC
    // of two 470 ohm resistors in series and 0.47 uF.
    if (pulses && (previousError > 0) != (error > 0)) scaleUs = 380;
    previousError = error;
    int headroom = error > 0 ? 1024 - raw : raw;
    uint16_t us = scaleUs * abs(error) / headroom;
    digitalWrite(pin, error > 0 ? HIGH : LOW);
    if (spacing < 20 && us <= 12) {
      shortPulse(pin, us);
    } else {
      pinMode(pin, OUTPUT);
      if (us > 4) delayMicroseconds(us - 4);
      pinMode(pin, INPUT); // also clears the pull-up on Arduino AVR
    }
    raw = measure(i);
  }
}

bool readCell(uint8_t i, uint16_t &raw) {
  raw = measure(i);
  uint16_t goal = target(decode(raw));
  if (abs(int(raw) - int(goal)) <= margin) return true;
  return cellFault(i, false, raw, goal);
}

// During a long write, refresh the cells outside the write range. The
// written range is verified against the requested levels separately.
bool refreshExcept(uint8_t first, uint8_t end) {
  // Regenerate only from the charge measured now. No stored copy of the word.
  for (uint8_t i = 0; i < cells; ++i) {
    if (i >= first && i < end) continue;
    uint16_t raw;
    if (!readCell(i, raw) || !writeCell(i, decode(raw), raw, false)) return false;
  }
  lastRefresh = millis();
  return true;
}

void reportFault() {
  if (fault < 0) Serial.println(F("ERR INIT"));
  else {
    Serial.print(F("ERR A"));
    Serial.print(int(fault));
    Serial.print(faultWriting ? F(" WRITE ") : F(" READ "));
    Serial.print(faultRaw);
    Serial.print(' ');
    Serial.println(faultGoal);
  }
}

// Only the cells just written have known targets. After a correction, rescan
// the whole bank so the response never includes pre-correction measurements.
void sample(uint8_t first, uint8_t end, const uint8_t *written) {
  uint16_t adc[MAX_CELLS];
  for (uint8_t pass = 0; ; ++pass) {
    bool corrected = false;
    for (uint8_t i = 0; i < cells; ++i) {
      if (i < first || i >= end) {
        if (!readCell(i, adc[i])) return reportFault();
        continue;
      }
      adc[i] = measure(i);
      const uint16_t goal = target(written[i]);
      // Recenter narrow levels on the first scan so a correction on
      // another pin won't leave them on the edge during the rescan.
      uint8_t limit = (spacing < 20 && pass == 0) ? tolerance : margin - 2;
      if (abs(int(adc[i]) - int(goal)) <= limit) continue;
      if (pass == VERIFY_RETRIES) {
        cellFault(i, true, adc[i], goal);
        return reportFault();
      }
      if (!writeCell(i, written[i], adc[i], false)) return reportFault();
      corrected = true;
    }
    if (!corrected) break;
  }
  Serial.print(F("ADC "));
  Serial.print(spacing);
  for (uint8_t i = 0; i < cells; ++i) {
    Serial.print(' ');
    Serial.print(adc[i]);
  }
  Serial.print(F(" P"));
  Serial.println(chargePulses);
}

// Stream one addressed pair at a time. Hold both pins high-Z for all
// eight visits and refresh only between complete blocks. No payload cache.
void scan(const char *arg) {
  uint32_t id = 0;
  if (!*arg) {
    Serial.println(F("ERR SCAN"));
    return;
  }
  for (; *arg; ++arg) {
    if (*arg < '0' || *arg > '9' || (id = id * 10 + (*arg - '0')) > 65535) {
      Serial.println(F("ERR SCAN"));
      return;
    }
  }
  for (uint8_t first = 0; first < cells; first += 2) {
    const uint8_t width = first + 1 < cells ? 2 : 1;
    uint16_t sum[2] = {}, goal[2] = {};
    for (uint8_t visit = 0; visit < 8; ++visit) {
      for (uint8_t j = 0; j < width; ++j) {
        uint8_t i = first + j;
        analogRead(pins[i]); // discard after switching channels
        for (uint8_t k = 0; k < 8; ++k) {
          uint16_t raw = analogRead(pins[i]);
          if (visit == 0 && k == 0) goal[j] = target(decode(raw));
          // Do not average a transition into another apparently valid level.
          if (abs(int(raw) - int(goal[j])) > margin) {
            cellFault(i, false, raw, goal[j]);
            return reportFault();
          }
          sum[j] += raw; // 64 * 1023 fits in uint16_t
        }
      }
    }
    Serial.print(F("BLOCK "));
    Serial.print(id);
    Serial.print(' ');
    Serial.print(spacing);
    Serial.print(F(" A"));
    Serial.print(int(first));
    for (uint8_t j = 0; j < width; ++j) {
      Serial.print(' ');
      Serial.print((sum[j] + 4U) >> 3); // rounded eighths of one ADC count
    }
    Serial.println();
    if (!refreshExcept(0, 0)) return reportFault();
  }
  Serial.print(F("END "));
  Serial.print(id);
  Serial.print(F(" P"));
  Serial.println(chargePulses);
}

int8_t nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

void command(const char *line) {
  if (!strcmp(line, "HELLO")) {
    Serial.println(F("RAM64/6 MEGA2560 RC16"));
  } else if (!strcmp(line, "OFF")) {
    active = false;
    discharge(0);
    cells = 0;
    Serial.println(F("OK"));
  } else if (!strncmp(line, "INIT ", 5)) {
    if (!configure(line + 5)) {
      Serial.println(F("ERR STEP"));
      return;
    }
    fault = -1;
    chargePulses = 0;
    const uint8_t zeros[MAX_CELLS] = {};
    for (uint8_t i = 0; i < cells; ++i) {
      if (!writeCell(i, 0, measure(i), true)) return reportFault();
    }
    active = true;
    lastRefresh = millis();
    sample(0, cells, zeros);
  } else if (!active) {
    reportFault();
  } else if (!strcmp(line, "READ")) {
    sample(0, 0, nullptr);
  } else if (!strncmp(line, "SCAN ", 5)) {
    scan(line + 5);
  } else if (!strncmp(line, "TAIL ", 5) ||
             !strncmp(line, "WRITE ", 6)) {
    // Validate the whole byte range before any output. A byte boundary can
    // split a cell. Preserve its other bits from a fresh ADC conversion.
    const bool tail = line[0] == 'T';
    const uint8_t total = cells * bits;
    uint8_t address = total / 8;
    const char *data = line + (tail ? 5 : 6);
    if (!tail) {
      // A 96-bit bank also has byte addresses 10 and 11.
      if (data[0] >= '0' && data[0] <= '9' && data[1] == ' ') {
        address = data[0] - '0';
        data += 2;
      } else if (data[0] == '1' && (data[1] == '0' || data[1] == '1') && data[2] == ' ') {
        address = 10 + (data[1] - '0');
        data += 3;
      } else {
        Serial.println(F("ERR WRITE"));
        return;
      }
    }
    size_t n = strlen(data);
    bool valid = tail ? n == 2 && total % 8 != 0
                      : n > 0 && n <= 16 && !(n & 1) && address + n/2 <= total/8;
    for (size_t k = 0; k < n; ++k) valid &= nibble(data[k]) >= 0;
    if (valid && tail) {
      valid = (nibble(data[0]) * 16 + nibble(data[1])) < (1 << (total % 8));
    }
    if (!valid) {
      Serial.println(F("ERR WRITE"));
      return;
    }
    uint8_t first = 8 * address;
    uint8_t end = tail ? total : first + n * 4;
    const uint8_t firstCell = first / bits, endCell = (end + bits - 1) / bits;
    uint8_t written[MAX_CELLS];
    for (uint8_t i = firstCell; i < endCell; ++i) {
      uint8_t value = 0;
      if (i * bits < first || (i + 1) * bits > end) {
        uint16_t raw;
        if (!readCell(i, raw)) return reportFault();
        value = decode(raw);
      }
      for (uint8_t k = 0; k < bits; ++k) {
        uint8_t pos = i * bits + k;
        if (pos < first || pos >= end) continue;
        uint8_t j = pos - first;
        uint8_t digit = nibble(data[(j / 4) ^ 1]);
        value = (value & ~(1U << k)) | (((digit >> (j % 4)) & 1U) << k);
      }
      written[i] = value;
    }
    for (uint8_t i = firstCell; i < endCell; ++i) {
      if (spacing < 20 && millis() - lastRefresh >= 12 &&
          !refreshExcept(firstCell, endCell)) return reportFault();
      if (!writeCell(i, written[i], measure(i), true)) return reportFault();
    }
    sample(firstCell, endCell, written);
  } else {
    Serial.println(F("ERR COMMAND"));
  }
}

void setup() {
  for (uint8_t pin : pins) pinMode(pin, INPUT);
  DIDR0 = 0xff; // disable digital input buffers for intermediate analog voltages
  DIDR2 = 0xff;
  analogReference(DEFAULT);
  Serial.begin(115200);
}

void loop() {
  const uint8_t gapMs = bits >= 5 ? 5 : 20;
  if (active && millis() - lastRefresh >= gapMs) refreshExcept(0, 0);
  static char line[32];
  static uint8_t len = 0;
  static bool invalid = false;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      if (len && line[len - 1] == '\r') --len;
      line[len] = 0;
      if (invalid) Serial.println(F("ERR LINE"));
      else command(line);
      invalid = false;
      len = 0;
      break;
    }
    if (len >= sizeof(line) - 1 || c == 0) invalid = true;
    else line[len++] = c;
  }
}
