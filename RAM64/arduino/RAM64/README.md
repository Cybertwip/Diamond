# RAM64 for Arduino AVR

Use the same library in Arduino IDE, Arduino CLI and PowerEngine Space. It needs no wiring or external storage. It keeps compressed records in the microcontroller's SRAM. The capacitor bank sketch is a separate project.

## Choose a memory budget

| Board | Example arena | Maximum logical allocation | Static SRAM in Exhaustion |
| --- | ---: | ---: | ---: |
| Uno R3 | 512 B | 8 KiB | 708 B |
| Mega 2560 | 4 KiB | 64 KiB | 4,292 B |

The arena is part of the real 2 KiB or 8 KiB SRAM. Leave space for globals, the stack and interrupts. Every 128 logical bytes have a two-byte descriptor inside the arena. A page is stored as a literal prefix with trailing zeros omitted or a repeating power-of-two pattern. The 16× address limit is reachable with sufficiently repetitive data. With an empty heap and arbitrary raw bytes, about three quarters of the arena remains after metadata.

## Use a compressed allocation

```cpp
#include <RAM64.h>
RAM64Pool<512> memory;

void setup() {
  ram64_handle_t h = memory.allocate(memory.capacity());
  if (!h) return;
  uint8_t value = 42, copy = 0;
  bool ok = memory.write(h, 8191, &value, 1) && memory.read(h, 8191, &copy, 1);
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, ok && copy == value);
  memory.release(h);
}
void loop() {}
```

Use a multiple of eight bytes from 128 to 8192 that fits your sketch. Offsets and logical sizes use 32 bits. One transfer takes up to 65,535 bytes. `available()` counts unreserved logical pages in bytes. `used()` counts physical space including the page table and any fixed heap extent. Allocations round up to whole pages and enforce their original requested length. A failed write leaves the entire allocation unchanged. Pass independent input and output buffers outside the compressed storage. Each write uses one 128-byte page of stack scratch. Cost grows with page position and the amount of packed data moved.

For C, initialize a static `ram64_pool_t pool` and a static `uint8_t storage[512]` using `ram64_init(&pool, storage, sizeof storage)`. Use `ram64_alloc`, `ram64_write`, `ram64_read` and `ram64_free` with `&pool` first. Zero means allocation failure. Do not use handles after release or with another arena. The library is single-threaded. Keep calls outside interrupts.

## Route the sketch heap

Add `#include <RAM64.h>` and `RAM64_DEFINE_HEAP(512)` once at file scope in one AVR sketch tab. This defines the C allocator entry points for the entire sketch. Arduino AVR's new/delete call those entry points. Access the same pool through `ram64_heap()`. See [SharedHeap](examples/SharedHeap/SharedHeap.ino). Including the header alone preserves the existing allocator.

Ordinary pointers must keep stable addresses. They consume uncompressed bytes, share the same budget with handles and may fail under pressure. Check allocation results, avoid mixing heap implementations and release with the matching API. Stack variables, globals, hardware buffers and previously compiled HEX remain unchanged. No operating system or address translation is needed.

`RAM64History<N>` in `RAM64History.h` stores fixed-width telemetry records. Call `begin(pool, recordCount)` then `push(record)` and `read(age, out)`. Age zero is the newest record. On pressure it drops that history and retries the latest record. Check the return value. Keep the pool alive until the history is destroyed.

## Verify on a board

Install Diamond's `build/package/ram64/arduino/RAM64.zip` using **Sketch → Include Library → Add .ZIP Library**. Open **File → Examples → RAM64 → Exhaustion**, choose the correct board and port, then upload only to a spare board. Uploading replaces the current sketch. Open Serial Monitor at 115200 baud and reset. Look for `RAM64 PASS` after the logical size, complete write, overflow check and readback. The separate SharedHeap example prints `HEAP PASS`.
