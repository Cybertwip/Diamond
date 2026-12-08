.DEFAULT_GOAL := j36-ultra
.PHONY: all j36-ultra kernel kernel-refresh dtb tools tools-qualcomm tools-gui test-qualcomm test-build-pipeline alcatel-9006w alcatel-pixi7 alcatel-kernel alcatel-diagnostic alcatel-ui alcatel-prepare alcatel-busybox alcatel-rawprogram firmware-check firmware
GO ?= go
PYTHON ?= python3
ARCHITECTURE ?= $(or $(DIAMOND_ARCHITECTURE),32)
ifneq ($(ARCHITECTURE),32)
ifneq ($(ARCHITECTURE),64)
$(error ARCHITECTURE must be 32 or 64)
endif
endif
export ARCHITECTURE
PACKAGE_ARCH := $(if $(filter 64,$(ARCHITECTURE)),arm64,arm)
BOARD_PACKAGE_ROOT := build/package/$(PACKAGE_ARCH)
BOARD_REPORT_ROOT := build/reports/$(PACKAGE_ARCH)
HOST_TOOL_TAGS ?= $(shell pkg-config --exists libusb-1.0 2>/dev/null && echo libusb)
MVII_FLASH_DRIVERS ?= $(abspath MVII/flash)
all: j36-ultra
j36-ultra:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --mali
kernel:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --kernel-only
kernel-refresh:
	bash build-device.sh kernel-refresh --architecture "$(ARCHITECTURE)" $(KERNEL_ARGS)
dtb:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --check-architecture
	bash build-j36-ultra-dtb.sh
tools:
	$(PYTHON) device/common/host_tools.py --go "$(GO)"
tools-qualcomm: tools
tools-gui:
	pkg-config --exists libusb-1.0
	mkdir -p build/package/tools
	cd tools && CGO_ENABLED=1 $(GO) build -trimpath -tags 'gui,libusb' -o ../build/package/tools/mvii-flash-gui ./cmd/mvii-flash
test-build-pipeline:
	$(PYTHON) -m unittest discover -s tests -v
	$(PYTHON) device/alcatel-9006w/mainline/test_captured.py
test-qualcomm: test-build-pipeline
	cd tools && $(GO) test $(if $(HOST_TOOL_TAGS),-tags '$(HOST_TOOL_TAGS)') ./internal/qdl/... ./internal/qdlcli/... ./cmd/mvii-flash
	cd device/alcatel-9006w/target-tools && $(GO) test ./...
	python3 -m unittest discover -s device/alcatel-9006w/tests -v
alcatel-9006w:
	GO="$(GO)" bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" $(ALCATEL_ARGS)
alcatel-pixi7: alcatel-9006w
alcatel-kernel:
	bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" --kernel-only $(ALCATEL_ARGS)
alcatel-diagnostic:
	bash build-device.sh alcatel-pixi7 --architecture "$(ARCHITECTURE)" --check-architecture
	DIAMOND_ARCHITECTURE="$(ARCHITECTURE)" GO="$(GO)" bash build-alcatel-9006w.sh --arch arm --runtime diagnostic --with-target-tools --output $(BOARD_REPORT_ROOT)/alcatel-pixi7/diagnostic/boot.img $(ALCATEL_ARGS)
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
	install -m 755 build/stage/mvii-flash/MVIIFlash.bin $(BOARD_PACKAGE_ROOT)/j36-ultra/MVIIFlash.bin.new
	mv $(BOARD_PACKAGE_ROOT)/j36-ultra/MVIIFlash.bin.new $(BOARD_PACKAGE_ROOT)/j36-ultra/MVIIFlash.bin

.PHONY: lk
lk:
	bash build-device.sh j36-ultra --architecture "$(ARCHITECTURE)" --check-architecture
	bash MVII/lk/build.sh
