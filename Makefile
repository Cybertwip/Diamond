.DEFAULT_GOAL := j36-ultra
.PHONY: all j36-ultra kernel kernel-refresh dtb tools tools-qualcomm tools-gui test-qualcomm test-build-pipeline alcatel-9006w alcatel-pixi7 alcatel-kernel alcatel-diagnostic alcatel-ui alcatel-prepare alcatel-busybox alcatel-rawprogram firmware-check firmware
GO ?= go
PYTHON ?= python3
HOST_TOOL_TAGS ?= $(shell pkg-config --exists libusb-1.0 2>/dev/null && echo libusb)
MVII_FLASH_DRIVERS ?= $(abspath MVII/flash)
all: j36-ultra
j36-ultra:
	bash build-device.sh j36-ultra --mali
kernel:
	bash build-device.sh j36-ultra --kernel-only
kernel-refresh:
	bash build-device.sh kernel-refresh $(KERNEL_ARGS)
dtb:
	bash build-j36-ultra-dtb.sh
tools:
	mkdir -p build/package/tools
	cd tools && $(GO) build -trimpath $(if $(HOST_TOOL_TAGS),-tags '$(HOST_TOOL_TAGS)') -o ../build/package/tools/ ./cmd/...
	install -m 755 tools/mixos-debug.py build/package/tools/mixos-debug
tools-qualcomm:
	pkg-config --exists libusb-1.0
	CGO_ENABLED=1 $(MAKE) tools HOST_TOOL_TAGS=libusb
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
	GO="$(GO)" bash build-device.sh alcatel-pixi7 $(ALCATEL_ARGS)
alcatel-pixi7: alcatel-9006w
alcatel-kernel:
	bash build-device.sh alcatel-pixi7 --kernel-only $(ALCATEL_ARGS)
alcatel-diagnostic:
	GO="$(GO)" bash build-alcatel-9006w.sh --runtime diagnostic --with-target-tools --output build/package/alcatel-pixi7/diagnostic/boot.img $(ALCATEL_ARGS)
alcatel-ui:
	$(PYTHON) device/alcatel-9006w/build-diamond-ui.py --prepare-toolchain --stage build/stage/alcatel-9006w-ui --output build/package/alcatel-pixi7/dashboard $(ALCATEL_UI_ARGS)
alcatel-prepare:
	$(PYTHON) device/alcatel-9006w/capture-device.py --device "$(ALCATEL_DEVICE)" $(ALCATEL_CAPTURE_ARGS)
alcatel-busybox:
	$(PYTHON) device/alcatel-9006w/prepare-busybox.py $(ALCATEL_BUSYBOX_ARGS)
alcatel-rawprogram:
	$(PYTHON) device/alcatel-9006w/generate-gpt-rawprogram.py --image build/package/alcatel-pixi7/boot.img --output build/package/alcatel-pixi7/rawprogram0.xml $(ALCATEL_XML_ARGS)
firmware-check:
	cd tools && MVII_FLASH_DRIVERS="$(MVII_FLASH_DRIVERS)" go test -count=1 ./cmd/mvii-flash -run '^TestMTKFeedPayloadNeverMirrorsFlashToDRAM$$'

firmware:
	bash MVII/flash/build.sh
	mkdir -p build/package/j36-ultra
	install -m 755 build/stage/mvii-flash/MVIIFlash.bin build/package/j36-ultra/MVIIFlash.bin.new
	mv build/package/j36-ultra/MVIIFlash.bin.new build/package/j36-ultra/MVIIFlash.bin

.PHONY: lk
lk:
	bash MVII/lk/build.sh
