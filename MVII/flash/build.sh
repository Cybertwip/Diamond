#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/../../build/stage/mvii-flash}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
if [[ "$(uname -s)" == Darwin ]]; then
    export PATH="/opt/homebrew/opt/llvm/bin:/opt/homebrew/opt/lld/bin:/usr/local/opt/llvm/bin:/usr/local/opt/lld/bin:$PATH"
fi
if [[ -n "${MVII_LLVM_ROOT:-}" ]]; then export PATH="$MVII_LLVM_ROOT/bin:$PATH"; fi
clang="${CLANG:-clang}"
objcopy="${LLVM_OBJCOPY:-llvm-objcopy}"
if [[ "${2:-}" == --if-available ]]; then
    # The native launcher can serve other boards on hosts without LLVM.
    for tool in "$clang" ld.lld "$objcopy"; do
        command -v "$tool" >/dev/null || exit 77
    done
fi
flags=(
    --target=armv7a-none-eabi
    -DMT6592_DEBUG_UART_BASE=MT6592_UART0_BASE
    -DMVII_MT6592_ASSUME_DRAM_READY=0
    -DMVII_MT6592_DRAM_PROBE_ADDR=0x82700000
    -DMVII_MT6592_ENABLE_INTERNAL_DRAM_INIT=1
    -DMVII_MT6592_LK_FB_ADDR=0x82700000
    -DMVII_MT6592_LK_FB_BPP=32
    -DMVII_MT6592_LK_FB_HEIGHT=480
    -DMVII_MT6592_LK_FB_PITCH=2560
    -DMVII_MT6592_LK_FB_WIDTH=640
    -DMVII_MT6592_PRESERVE_USB=1
    -DMVII_MT6592_STAGE1_FB_ADDR=0x82700000
    -O3
    -DNDEBUG
    --target=armv7a-none-eabi
    -mcpu=cortex-a7
    -marm
    # With the MMU off, odd halfword stores in packed USB descriptors fault.
    -mno-unaligned-access
    -mfloat-abi=soft
    -ffreestanding
    -fno-builtin
    -fno-pic
    -fno-pie
    -fno-stack-protector
    -ffunction-sections
    -fdata-sections
    -fno-unwind-tables
    -fno-asynchronous-unwind-tables
    -Wall
    -Wextra
    -Os
)
objects=()
for source in flash_stage.S flash_stage.c feed_usb.c stage1.c mt6592_pwrap.c mt6592_dram.c mt6592_bootinfo.c mt6592_bootstatus.c mt6592_msdc.c mt6592_uart.c backlight.c dsi_drv.c lcd_drv.c; do
    object="$out/$source.o"
    "$clang" "${flags[@]}" -I"$here" -c "$here/$source" -o "$object"
    objects+=("$object")
done
"$clang" --target=armv7a-none-eabi -mcpu=cortex-a7 -marm -mfloat-abi=soft -fuse-ld=lld -nostdlib -static -Wl,--build-id=none -Wl,--gc-sections -T"$here/flash_stage_linker.ld" -Wl,-Map="$out/MVIIFlash.map" "${objects[@]}" -o "$out/MVIIFlash.elf"
"$objcopy" -O binary "$out/MVIIFlash.elf" "$out/MVIIFlash.bin"
wc -c "$out/MVIIFlash.bin"
