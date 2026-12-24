// Each logical page has its own repeating pattern. No external wiring.
#include <RAM64.h>
#ifdef __AVR_ATmega2560__
RAM64Pool<4096> memory;
#else
RAM64Pool<512> memory;
#endif

bool exhaust() {
  ram64_handle_t h = memory.allocate(memory.capacity());
  if (!h || memory.available() || memory.allocate(1)) return false;
  byte page[128];
  for (byte pass = 0; pass < 2; ++pass) {
    for (uint32_t at = 0; at < memory.capacity(); at += sizeof page) {
      if (pass && !memory.read(h, at, page, sizeof page)) return false;
      for (byte j = 0; j < sizeof page; ++j) {
        byte value = (j & 1) ? (at >> 15) + 1 : (at >> 7);
        if (!pass) page[j] = value;
        else if (page[j] != value) return false;
      }
      if (!pass && !memory.write(h, at, page, sizeof page)) return false;
    }
  }
  Serial.print(F("used=")); Serial.println(memory.used());
  return memory.release(h) && memory.available() == memory.capacity();
}

void setup() {
  Serial.begin(115200);
  Serial.print(F("physical=")); Serial.println(memory.capacity() / RAM64_FACTOR);
  Serial.print(F("logical=")); Serial.println(memory.capacity());
  Serial.println(exhaust() ? F("RAM64 PASS") : F("RAM64 FAIL"));
}
void loop() {}
