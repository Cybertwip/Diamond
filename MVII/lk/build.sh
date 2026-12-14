#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
default_out="$root/build/package/arm/j36-ultra"
if [[ "${LK_RAM64:-0}" == 1 ]]; then
    if [[ "${LK_PANEL:-jd9365}" != jd9365 || "${LK_HEADLESS:-0}${LK_DISPLAY_TEST:-0}${LK_STOCK_RECOVERY:-0}" != 000 ]]; then
        echo "RAM64 LK requires the standard graphical J36 Ultra target" >&2; exit 2
    fi
    default_out="$root/build/package/ram64/boards/j36-ultra"
fi
if [[ "${LK_STOCK_RECOVERY:-0}" == 1 || "${LK_HEADLESS:-0}" == 1 || "${LK_DISPLAY_TEST:-0}" == 1 || "${LK_PANEL:-jd9365}" != jd9365 ]]; then
    default_out="$root/build/stage/j36-ultra/diagnostics"
fi
out="${1:-$default_out}"
mkdir -p "$out" "$root/build/stage/lk"
out="$(cd "$out" && pwd)"
if [[ "${LK_STOCK_RECOVERY:-0}" == 1 ]]; then
    python3 "$here/stock_image.py" "$here/stock/lk.bin" "$out/diamond-lk-stock-recovery.img"
    exit 0
fi
work="$root/build/stage/lk"
if [[ "${LK_RAM64:-0}" == 1 ]]; then
    work="$root/build/stage/ram64-lk"
    mkdir -p "$work"
fi
if [[ "$(uname -s)" == Darwin ]]; then export PATH="/usr/local/opt/llvm/bin:/usr/local/opt/lld/bin:$PATH"; fi
if [[ -n "${MVII_LLVM_ROOT:-}" ]]; then export PATH="$MVII_LLVM_ROOT/bin:$PATH"; fi
cargo_flags=()
panel="${LK_PANEL:-jd9365}"
case "$panel" in nv3051f|jd9365) ;; *) echo "Unknown LK_PANEL: $panel" >&2; exit 2;; esac
if [[ "${LK_HEADLESS:-0}" == 1 && "${LK_DISPLAY_TEST:-0}" == 1 ]]; then
    echo "Display test requires graphical LK" >&2; exit 2
fi
sources=("$here/startup.S" "$here/board_led.c" "$here/park_charge.c" "$here/mt6592_smp.c" "$here/../flash/mt6592_msdc.c" "$here/../flash/mt6592_uart.c" "$here/../flash/mt6592_pwrap.c")
if [[ "${LK_HEADLESS:-0}" == 1 ]]; then
    cargo_flags+=(--no-default-features)
    stem=diamond-lk-headless
    if [[ "${LK_POWER_TEST:-0}" == 1 ]]; then
        cargo_flags+=(--features power-test)
        stem=diamond-lk-power-test
    fi
else
    if [[ "${LK_POWER_TEST:-0}" == 1 ]]; then
        echo "Power test requires LK_HEADLESS=1" >&2; exit 2
    fi
    stem=diamond-lk
    if [[ "${LK_RAM64:-0}" == 1 ]]; then
        cargo_flags+=(--features ram64)
        stem=ram64-lk
    fi
    sources+=("$here/display.c" "$here/splash_keys.c" "$here/splash_clock.c")
    for driver in backlight lcd_drv; do sources+=("$here/../flash/$driver.c"); done
    if [[ "$panel" == jd9365 ]]; then
        sources+=("$root/device/j36-ultra/mvii-board/dsi_drv.c")
    else
        sources+=("$here/../flash/dsi_drv.c")
        stem=diamond-lk-nv3051f
    fi
    if [[ "${LK_DISPLAY_TEST:-0}" == 1 ]]; then
        cargo_flags+=(--features display-test)
        stem="$stem-display-test"
    fi
fi
# The abort vector refers to the original guarded LCD register read state.
if [[ "${LK_HEADLESS:-0}" == 1 ]]; then
    printf 'volatile unsigned mt6592_stage1_abort_flag, mt6592_stage1_abort_resume;\n' > "$work/headless.c"
    sources+=("$work/headless.c")
fi
cargo build --manifest-path "$here/Cargo.toml" --locked --release --target armv7a-none-eabi --target-dir "$work/cargo" "${cargo_flags[@]}"
clang="${CLANG:-clang}"
flags=(--target=armv7a-none-eabi -mcpu=cortex-a7 -marm -mfloat-abi=soft -Os -Wall -Wextra -Werror -ffreestanding -fno-builtin -fno-pic -fno-stack-protector -ffunction-sections -fdata-sections -fno-unwind-tables -fno-asynchronous-unwind-tables -DMVII_MT6592_WARM_LK=1 -DMVII_MT6592_PRESERVE_USB=0 -DMVII_MT6592_ASSUME_DRAM_READY=1 -DMVII_MT6592_LK_FB_ADDR=0x82700000 -DMVII_MT6592_LK_FB_BPP=32 -DMVII_MT6592_LK_FB_WIDTH=640 -DMVII_MT6592_LK_FB_HEIGHT=480 -DMVII_MT6592_LK_FB_PITCH=2560)
if [[ "${LK_HEADLESS:-0}" != 1 && "$panel" == jd9365 ]]; then
    flags+=(-DMVII_J36_LK_JD9365=1)
fi
linker="$here/linker.ld"
if [[ "${LK_DISPLAY_TEST:-0}" == 1 ]]; then
    flags+=(-DMVII_LK_DISPLAY_TEST=1)
    # Match the original Microsoft stage1 diagnostic memory budget.
    linker="$work/display-test.ld"
    sed -e 's/LENGTH = 512K/LENGTH = 128K/' \
        -e 's/__stack_top - 0x10000/__stack_top - 0x2000/' \
        "$here/linker.ld" > "$linker"
fi
objects=()
for source in "${sources[@]}"; do
    object="$work/$(basename "$source").o"
    "$clang" "${flags[@]}" -I"$here/../flash" -c "$source" -o "$object"
    objects+=("$object")
done
"$clang" --target=armv7a-none-eabi -mcpu=cortex-a7 -marm -mfloat-abi=soft -fuse-ld=lld -nostdlib -static -Wl,--build-id=none -Wl,--gc-sections -T"$linker" -Wl,-Map="$work/$stem.map" "${objects[@]}" "$work/cargo/armv7a-none-eabi/release/libdiamond_lk.a" -o "$work/$stem.elf"
"${LLVM_OBJCOPY:-llvm-objcopy}" -O binary "$work/$stem.elf" "$work/$stem.bin"
python3 "$here/pack.py" "$work/$stem.bin" "$out/$stem.img"
