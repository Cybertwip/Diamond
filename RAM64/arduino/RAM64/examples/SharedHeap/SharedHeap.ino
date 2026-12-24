#include <RAM64.h>
// Define once per sketch. The core's new/delete use malloc/free on AVR.
RAM64_DEFINE_HEAP(512)

bool sharedTest() {
  ram64_pool_t *pool = ram64_heap();
  uint16_t before = ram64_used(pool);
  byte *fixed = new byte[64];
  if (!fixed || ram64_used(pool) < before + 64) return false;
  fixed[0] = 73;
  ram64_handle_t h = ram64_alloc(pool, ram64_capacity(pool));
  if (!h) return false;
  const byte data[] = {3, 1, 4};
  byte copy[3];
  bool ok = ram64_write(pool, h, 8192UL - 3, data, 3) &&
            ram64_read(pool, h, 8192UL - 3, copy, 3) && !memcmp(data, copy, 3) &&
            fixed[0] == 73 && ram64_free(pool, h);
  delete[] fixed;
  return ok && ram64_used(pool) == before;
}
void setup() {
  Serial.begin(115200);
  Serial.println(sharedTest() ? F("HEAP PASS") : F("HEAP FAIL"));
}
void loop() {}
