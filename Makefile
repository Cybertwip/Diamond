.DEFAULT_GOAL := j36-ultra
.PHONY: all j36-ultra kernel kernel-refresh dtb tools tools-qualcomm tools-gui test-qualcomm test-build-pipeline alcatel-9006w alcatel-pixi7 alcatel-kernel alcatel-diagnostic alcatel-ui alcatel-prepare alcatel-busybox alcatel-rawprogram firmware-check firmware
GO ?= go
PYTHON ?= python3
ARCHITECTURE ?= $(or $(DIAMOND_ARCHITECTURE),32)
# Only paired releases build and bind a shared apps image.
WITH_APPS ?= 0
BOARD_BUILD_ARGS = $(if $(filter 1,$(WITH_APPS)),,--board-only)
ifneq ($(ARCHITECTURE),32)
ifneq ($(ARCHITECTURE),64)
$(error ARCHITECTURE must be 32 or 64)
endif
endif
export ARCHITECTURE
PACKAGE_ARCH := $(if $(filter 64,$(ARCHITECTURE)),arm64,arm)
BOARD_PACKAGE_ROOT := build/package/$(PACKAGE_ARCH)
BOARD_REPORT_ROOT := build/stage/reports/$(PACKAGE_ARCH)
HOST_TOOL_TAGS ?= $(shell pkg-config --exists libusb-1.0 2>/dev/null && echo libusb)
MVII_FLASH_DRIVERS ?= $(abspath MVII/flash)
all: j36-ultra
.PHONY: gsv1201s-receiver gsv1201s-viewer test-gsv1201s
gsv1201s-receiver:
	$(MAKE) -C device/gsv1201s all
gsv1201s-viewer:
	$(MAKE) -C device/gsv1201s viewer
test-gsv1201s:
	$(MAKE) -C device/gsv1201s test

.PHONY: diamond-virtual test-emulator
diamond-virtual:
	$(PYTHON) device/diamond-virtual/build.py --architecture "$(ARCHITECTURE)"
test-emulator: diamond-virtual
	./emulate diamond-virtual --smoke

GALAXY_BOARDS := galaxy-a06-4g galaxy-a06-5g galaxy-a15-4g galaxy-a15-5g galaxy-a55-5g
.PHONY: samsung test-samsung $(GALAXY_BOARDS)
samsung test-samsung $(GALAXY_BOARDS): ARCHITECTURE = 64
samsung: $(GALAXY_BOARDS) diamond-virtual
$(GALAXY_BOARDS):
	$(PYTHON) device/samsung/build.py $@ --architecture "$(ARCHITECTURE)"
test-samsung: samsung
	@set -e; for board in $(GALAXY_BOARDS); do \
		./emulate "$$board" --smoke --no-apps --native-resolution; \
		./emulate "$$board" --diagnostic --native-resolution; \
	done

.PHONY: vizio-m260va vizio-m260va-mx test-vizio vizio-usb-photos vizio-inspect vizio-stock vizio-records
.PHONY: vizio-emulator vizio-ram-update test-vizio-package vizio-fit vizio-pkg vizio-pkg-unsigned test-vizio-epk
# Publish the RAM diagnostic and, with a compatible stock input, the VGA firmware.
vizio-m260va: vizio-m260va-mx
vizio-m260va-mx: vizio-emulator vizio-ram-update
ifneq ($(wildcard firmware/vizio-m260va-mx/VIZIO_M260VA.bin),)
	$(PYTHON) device/vizio-m260va-mx/fit.py
endif
	@echo "MT5387 bring-up only. No stock Vizio USB package was generated."
vizio-emulator vizio-ram-update test-vizio vizio-usb-photos: ARCHITECTURE = 32
vizio-emulator:
	@test "$(ARCHITECTURE)" = 32 || { echo 'The ARM926 prototype requires ARCHITECTURE=32.'; exit 1; }
	$(PYTHON) device/vizio-m260va-mx/build.py
vizio-ram-update: vizio-drivers vizio-kernel
	@test "$(ARCHITECTURE)" = 32 || { echo 'The MT5387 requires ARCHITECTURE=32.'; exit 1; }
	$(PYTHON) device/vizio-m260va-mx/package.py
test-vizio-package:
	$(PYTHON) device/vizio-m260va-mx/package.py --verify-only
vizio-fit: vizio-drivers
	$(PYTHON) device/vizio-m260va-mx/fit.py
test-vizio-epk: vizio-fit
	$(PYTHON) device/vizio-m260va-mx/check_epk.py
vizio-pkg-unsigned: vizio-drivers
	$(PYTHON) device/vizio-m260va-mx/fit.py --unsigned-pkg
vizio-pkg: vizio-drivers
	$(PYTHON) device/vizio-m260va-mx/fit.py --pkg
test-vizio: vizio-emulator
	./emulate vizio-m260va-mx --smoke
vizio-usb-photos: test-vizio
	$(PYTHON) device/vizio-m260va-mx/photos.py
vizio-inspect:
	@$(PYTHON) device/vizio-m260va-mx/inspect_firmware.py
vizio-stock:
	@$(PYTHON) device/vizio-m260va-mx/stock.py
vizio-records:
	@$(PYTHON) device/vizio-m260va-mx/stock.py --records
.PHONY: vizio-drivers test-vizio-drivers test-vizio-linux vizio-kernel test-vizio-kernel
vizio-drivers:
	$(PYTHON) device/vizio-m260va-mx/port.py
test-vizio-drivers:
	$(PYTHON) device/vizio-m260va-mx/port.py --test
test-vizio-linux:
	./emulate vizio-m260va-mx --linux
vizio-kernel:
	$(PYTHON) device/vizio-m260va-mx/kernel.py
test-vizio-kernel: vizio-kernel
	$(PYTHON) device/vizio-m260va-mx/softboot.py --local-kernel

# Installable AVR library and independent checks. Only sync writes to PowerEngine.
POWERENGINE ?= $(HOME)/Projects/PowerEngineV3/PowerEngine
.PHONY: arduino test-arduino sync-arduino check-arduino
arduino:
	$(PYTHON) -B RAM64/arduino/build.py
test-arduino:
	$(PYTHON) -B RAM64/arduino/build.py --test
sync-arduino:
	$(PYTHON) -B RAM64/arduino/build.py --powerengine "$(POWERENGINE)"
check-arduino:
	$(PYTHON) -B RAM64/arduino/build.py --powerengine "$(POWERENGINE)" --check

# Desktop simulator and Arduino Mega 2560 serial panel.
MEGA_SOURCE := RAM64/mega
MEGA_OUTPUT := $(abspath build/package/ram64/mega)
MEGA_HOST := $(if $(filter Darwin,$(shell uname -s)),macos,linux)
MEGA_TARGETS = $(or $(PLATFORM),$(MEGA_HOST))
mega test-mega: export CARGO_TARGET_DIR := $(abspath build/stage/ram64-mega/cargo)
.PHONY: mega test-mega
mega:
	@set -eu; for host in $(MEGA_TARGETS); do \
		case "$$host" in \
			macos|windows) sh "$(MEGA_SOURCE)/package-$$host.sh" ;; \
			linux) test "$$(uname -s)" = Linux || { echo "Build the Linux Mega panel on Linux" >&2; exit 2; }; \
				cargo build --locked --release --manifest-path "$(MEGA_SOURCE)/Cargo.toml"; \
				mkdir -p "$(MEGA_OUTPUT)"; install -m 755 "$$CARGO_TARGET_DIR/release/ram64-lab" "$(MEGA_OUTPUT)/ram64-lab" ;; \
			*) echo "Choose macos, windows or linux" >&2; exit 2 ;; \
		esac; \
	done

test-mega:
	cargo test --locked --manifest-path "$(MEGA_SOURCE)/Cargo.toml"
	$(PYTHON) -B $(MEGA_SOURCE)/validation/check_samples.py
	$(PYTHON) -B $(MEGA_SOURCE)/validation/check_hello.py

# Standalone J36 workers and local compressed memory launcher.
.PHONY: dram test-dram hyper test-hyper
dram:
	$(PYTHON) -B RAM64/dram/build.py
test-dram: dram
	$(PYTHON) -B RAM64/dram/tests/check.py
hyper:
	$(PYTHON) -B RAM64/HyperLauncher/build.py $(PLATFORM)
test-hyper: hyper
	$(PYTHON) -B RAM64/HyperLauncher/build.py --check $(PLATFORM)

# Build RAM64 launchers with one shared WebAssembly page. Apple packages need Xcode.
.PHONY: platform
RAM64_DEFAULTS = web windows linux android $(if $(filter Darwin,$(shell uname -s)),macos ios simulator)
platform: RAM64_TARGETS = $(or $(PLATFORM),$(APP_TARGETS),$(RAM64_DEFAULTS))
platform: export PYTHONDONTWRITEBYTECODE := 1
platform:
	$(PYTHON) RAM64/app/build.py $(if $(filter 1,$(REUSE_PAGE)),--reuse-page) $(RAM64_TARGETS)
	$(PYTHON) RAM64/app/check_packages.py $(RAM64_TARGETS)

.PHONY: apps
apps:
	$(PYTHON) device/common/tablet_apps.py --architecture "$(ARCHITECTURE)" $(if $(APPS_BUNDLE),--output "$(APPS_BUNDLE)")
.PHONY: neogeo
neogeo:
	$(PYTHON) apps/neogeo/build.py $(or $(PLATFORM),all)
.PHONY: x86-runtime
x86-runtime:
	$(PYTHON) device/common/box_runtime.py --architecture "$(ARCHITECTURE)"

j36-ultra:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --mali --raw-images-only $(BOARD_BUILD_ARGS)
kernel:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --kernel-only
kernel-refresh:
	bash build-device.sh kernel-refresh --architecture "$(ARCHITECTURE)" $(KERNEL_ARGS)
dtb:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --check-architecture
	bash build-j36-ultra-dtb.sh
tools:
	$(PYTHON) device/common/host_tools.py --go "$(GO)" $(if $(PLATFORM),--platform "$(PLATFORM)")
.PHONY: stream test-stream test-stream-display
stream:
	$(PYTHON) -B tools/stream/package.py $(if $(PLATFORM),--platform "$(PLATFORM)")
test-stream:
	$(PYTHON) -B tools/stream/package.py --test $(if $(PLATFORM),--platform "$(PLATFORM)")
test-stream-display:
	$(PYTHON) -B tools/stream/package.py --display-test
tools-qualcomm: tools
tools-gui:
	pkg-config --exists libusb-1.0
	mkdir -p build/package/tools
	cd tools && CGO_ENABLED=1 $(GO) build -trimpath -tags 'gui,libusb' -o ../build/package/tools/mvii-flash-gui ./cmd/mvii-flash
.PHONY: test-vault
test-vault:
	mkdir -p build/stage/vault
	$(CC) -std=c11 -Wall -Wextra -Werror device/joinet-j13/kernel/hid/test_hid.c -o build/stage/vault/test-hid
	build/stage/vault/test-hid
	$(CC) -std=c11 -Wall -Wextra -Werror -DJ13_GAMEPAD device/joinet-j13/kernel/hid/test_hid.c -o build/stage/vault/test-pad
	build/stage/vault/test-pad
	$(CC) -std=c11 -Wall -Wextra -Werror apps/vault/tests/host.c $$(pkg-config --cflags --libs libfido2) -o build/stage/vault/libfido-host
	cd apps/vault && VAULT_TEST_HOST="$(CURDIR)/build/stage/vault/libfido-host" $(GO) test -count=1 ./...
	GO="$(GO)" $(PYTHON) apps/vault/browser.py

test-build-pipeline:
	$(PYTHON) -m unittest discover -s tests -v
	$(PYTHON) -m unittest discover -s device/common -p test_component_ota.py -v
	$(PYTHON) -m unittest discover -s device/common -p test_shared_build_cache.py -v
	$(PYTHON) device/alcatel-9006w/mainline/test_captured.py
test-qualcomm: test-build-pipeline
	cd tools && $(GO) test $(if $(HOST_TOOL_TAGS),-tags '$(HOST_TOOL_TAGS)') ./internal/qdl/... ./internal/qdlcli/... ./cmd/mvii-flash
	cd device/alcatel-9006w/target-tools && $(GO) test ./...
	python3 -m unittest discover -s device/alcatel-9006w/tests -v
alcatel-9006w:
	GO="$(GO)" bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" $(BOARD_BUILD_ARGS) $(ALCATEL_ARGS)
alcatel-pixi7: alcatel-9006w
alcatel-kernel:
	bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" --kernel-only $(ALCATEL_ARGS)
alcatel-diagnostic:
	$(PYTHON) device/alcatel-9006w/build-diagnostic.py --architecture "$(ARCHITECTURE)" --go "$(GO)" $(ALCATEL_DIAGNOSTIC_ARGS)
alcatel-ui:
	bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" --check-architecture
	DIAMOND_ARCHITECTURE="$(ARCHITECTURE)" $(PYTHON) device/alcatel-9006w/build-diamond-ui.py --prepare-toolchain --stage build/stage/alcatel-9006w-ui --output $(BOARD_REPORT_ROOT)/alcatel-pixi7/ui/dashboard $(ALCATEL_UI_ARGS)
alcatel-prepare: tools
	$(PYTHON) device/alcatel-9006w/capture-device.py --device "$(ALCATEL_DEVICE)" $(ALCATEL_CAPTURE_ARGS)
alcatel-busybox:
	$(PYTHON) device/alcatel-9006w/prepare-busybox.py $(ALCATEL_BUSYBOX_ARGS)
alcatel-rawprogram:
	$(error alcatel-rawprogram is retired; make alcatel-pixi7 creates release.json, then use ./flash alcatel-pixi7 diamond or ./flash alcatel-pixi7 apps)
firmware-check:
	cd tools && MVII_FLASH_DRIVERS="$(MVII_FLASH_DRIVERS)" go test -count=1 ./cmd/mvii-flash -run '^TestMTKFeedPayloadNeverMirrorsFlashToDRAM$$'

firmware:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --check-architecture
	bash MVII/flash/build.sh
	mkdir -p $(BOARD_PACKAGE_ROOT)/j36-ultra
	install -m 755 build/stage/mvii-flash/MVIIFlash.bin build/stage/mvii-flash/MVIIFlash.bin.new
	mv build/stage/mvii-flash/MVIIFlash.bin.new $(BOARD_PACKAGE_ROOT)/j36-ultra/MVIIFlash.bin

.PHONY: lk
lk:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --check-architecture
	bash MVII/lk/build.sh

# A captured kernel and its vendor modules are a pair. Keep the optional
# source build independent so it cannot inherit modules for a different ABI.
.PHONY: joinet-j13 joinet-j13-diagnostic joinet-j13-busybox joinet-j13-inventory joinet-j13-target joinet-j13-ui joinet-j13-initramfs joinet-j13-kernel joinet-j13-boot joinet-j13-check joinet-j13-apps joinet-j13-package
J13_BUSYBOX_ARCH ?= arm
J13_STAGE := build/stage/joinet-j13
J13_REPORT := $(BOARD_REPORT_ROOT)/joinet-j13
J13_PACKAGE := $(BOARD_PACKAGE_ROOT)/joinet-j13
J13_SOURCE_BUILD := $(strip $(J13_KERNEL_SOURCE) $(J13_KERNEL_CONFIG))
J13_STOCK_ROOTS := firmware/joinet-j13/stock $(J13_STAGE)/stock
J13_CAPTURE := $(firstword $(foreach dir,$(J13_STOCK_ROOTS),$(if $(wildcard $(dir)/misc/boot.img),$(dir))))
J13_BUNDLED_STOCK := $(J13_STAGE)/bundled-stock
J13_STOCK ?= $(if $(J13_SOURCE_BUILD),,$(or $(J13_CAPTURE),$(J13_BUNDLED_STOCK)))
J13_APPS ?= $(if $(strip $(J13_STOCK)),$(WITH_APPS),0)
J13_APPS_IMAGE := $(J13_STAGE)/apps/diamond-apps.img
joinet-j13: joinet-j13-kernel $(if $(strip $(J13_STOCK)),joinet-j13-package)
	@echo 'J13 ARMv7 build complete. The source-built kernel is for development only.'
joinet-j13-check:
	@test "$(J13_APPS)" = 0 || { test "$(J13_APPS)" = 1 && test -n "$(strip $(J13_STOCK))"; } || { echo 'J13_APPS must be 0 or 1. The apps image needs the matching J13 stock capture.' >&2; exit 2; }
	@test "$(ARCHITECTURE)" = 32 && test "$(J13_BUSYBOX_ARCH)" = arm || { echo 'The identified J13 is ARMv7. Use ARCHITECTURE=32 and J13_BUSYBOX_ARCH=arm.' >&2; exit 2; }
	@test -z "$(strip $(J13_STOCK))" || test -z "$(J13_SOURCE_BUILD)" || { echo 'Select the captured stock kernel or a source build.' >&2; exit 2; }
joinet-j13-diagnostic: joinet-j13-busybox joinet-j13-target
	@echo 'J13 diagnostics ready. Use ./flash joinet-j13 diagnostic --yes to stage via ADB.'
joinet-j13-inventory:
	bash device/joinet-j13/collect-hardware.sh $(J13_ADB_SERIAL)
joinet-j13-busybox: joinet-j13-check
	$(PYTHON) device/alcatel-9006w/prepare-busybox.py --arch arm --output $(J13_STAGE)/busybox $(J13_BUSYBOX_ARGS)
joinet-j13-target: joinet-j13-check
	mkdir -p $(J13_STAGE)
	cd device/joinet-j13/target-tools && CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 $(GO) build -buildvcs=false -trimpath -ldflags="-s -w" -o ../../../$(J13_STAGE)/diamond-target .
joinet-j13-ui: joinet-j13-check
	$(PYTHON) device/alcatel-9006w/build-diamond-ui.py --board joinet-j13 --prepare-toolchain --stage $(J13_STAGE)/ui --output $(J13_STAGE)/dashboard $(J13_UI_ARGS)
joinet-j13-apps: joinet-j13-check
	$(PYTHON) device/joinet-j13/build-apps.py --stage $(J13_STAGE) --output $(J13_STAGE)/apps
ifeq ($(J13_STOCK),$(J13_BUNDLED_STOCK))
.PHONY: joinet-j13-inputs
joinet-j13-inputs: joinet-j13-check
	$(PYTHON) device/joinet-j13/ci-inputs.py restore device/joinet-j13/kernel/stock-inputs.zip --stock "$(J13_STOCK)"
joinet-j13-initramfs: joinet-j13-inputs
endif
joinet-j13-initramfs: joinet-j13-ui joinet-j13-busybox joinet-j13-target $(if $(filter 1,$(J13_APPS)),joinet-j13-apps)
	$(PYTHON) device/joinet-j13/build-initramfs.py --stage $(J13_STAGE) --output $(J13_REPORT)/initramfs-joinet-j13.cpio.gz $(if $(strip $(J13_STOCK)),--stock "$(J13_STOCK)") $(if $(filter 1,$(J13_APPS)),--apps $(J13_APPS_IMAGE)) $(J13_INITRAMFS_ARGS)
joinet-j13-boot: joinet-j13-initramfs
	@test -n "$(strip $(J13_STOCK))" || { echo 'Capture the J13 stock files with ./flash joinet-j13 kernel-info --capture-stock $(J13_STAGE)/stock first.' >&2; exit 2; }
	$(PYTHON) device/joinet-j13/build-boot.py --stock "$(J13_STOCK)" --ramdisk $(J13_REPORT)/initramfs-joinet-j13.cpio.gz --output $(J13_REPORT)/boot.img
joinet-j13-package: joinet-j13-boot
	$(PYTHON) device/joinet-j13/package.py --report $(J13_REPORT) --output $(J13_PACKAGE) --stock "$(J13_STOCK)" $(if $(filter 1,$(J13_APPS)),--apps $(J13_APPS_IMAGE))
ifneq ($(J13_SOURCE_BUILD),)
joinet-j13-kernel: joinet-j13-initramfs
	$(PYTHON) device/joinet-j13/build-kernel.py --source "$(J13_KERNEL_SOURCE)" --config "$(J13_KERNEL_CONFIG)" --ramdisk $(J13_REPORT)/initramfs-joinet-j13.cpio.gz --stage $(J13_STAGE)/kernel --output $(J13_REPORT)/kernel $(J13_KERNEL_ARGS)
else
# Keep the new kernel and its module-free ramdisk separate from the stock ABI.
ifneq ($(strip $(J13_STOCK)),)
joinet-j13-kernel: joinet-j13-ui joinet-j13-busybox joinet-j13-target
	$(PYTHON) device/joinet-j13/build-initramfs.py --stage $(J13_STAGE) --output $(J13_REPORT)/mainline/initramfs.cpio.gz
	$(PYTHON) device/joinet-j13/build-mainline.py --ramdisk $(J13_REPORT)/mainline/initramfs.cpio.gz $(J13_KERNEL_ARGS)
else
joinet-j13-kernel: joinet-j13-initramfs
	$(PYTHON) device/joinet-j13/build-mainline.py --ramdisk $(J13_REPORT)/initramfs-joinet-j13.cpio.gz $(J13_KERNEL_ARGS)
endif
endif
