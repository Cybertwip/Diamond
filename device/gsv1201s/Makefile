# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# No chip firmware or flash target. The ELF is for QEMU's ARM board only.
OUT := ../../build/stage/gsv1201s
CORE := ../common/usb-video
ARM_CC ?= arm-none-eabi-gcc
SDL2_FLAGS ?= $$(sdl2-config --cflags --libs)
PYTHON ?= python3
FLAGS := -std=gnu11 -Wall -Wextra -Werror -I$(CORE)
LCD_LD := ../vizio-m260va-mx/virtual.ld
DEPS := $(CORE)/stream.h $(CORE)/receive.c
ARM_FLAGS := -Os -mcpu=arm926ej-s -marm -ffreestanding -fno-builtin -nostdlib -Wl,-z,noexecstack

.PHONY: all viewer test
all: $(OUT)/receiver-versatilepb.elf viewer
viewer: $(OUT)/receiver-sdl

$(OUT):
	mkdir -p $@

$(OUT)/receiver-versatilepb.elf: start.S versatilepb.c $(DEPS) $(LCD_LD) | $(OUT)
	$(ARM_CC) $(FLAGS) $(ARM_FLAGS) -T $(LCD_LD) start.S versatilepb.c $(CORE)/receive.c -lgcc -o $@

$(OUT)/receiver-sdl: receiver.c $(DEPS) $(CORE)/encode.h | $(OUT)
	$(CC) $(FLAGS) -O2 receiver.c $(CORE)/receive.c $(SDL2_FLAGS) -o $@

$(OUT)/test-stream: test_stream.c $(DEPS) $(CORE)/encode.h ../j36-ultra/tools/diamond-mirror.c ../j36-ultra/tools/panel-capture.h ../j36-ultra/tools/stream-output.h ../j36-ultra/tools/stream-pad.h | $(OUT)
	$(CC) $(FLAGS) -O2 test_stream.c $(CORE)/receive.c -o $@

test: all $(OUT)/test-stream
	$(PYTHON) -B ../../tests/test_gsv1201s_flash.py
	$(PYTHON) -B test_receiver.py
	$(PYTHON) -B ../j36-ultra/tests/test_displaylink.py
	$(PYTHON) -B ../j36-ultra/tests/test_debug_bridge.py HostAppInstall BridgeTest.test_video_over_paired_usb
