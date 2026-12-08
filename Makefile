.PHONY: all kernel dtb tools tools-qualcomm tools-gui test-qualcomm alcatel-9006w alcatel-kernel firmware-check firmware mali
GO ?= go
HOST_TOOL_TAGS ?= $(shell pkg-config --exists libusb-1.0 2>/dev/null && echo libusb)
MVII_FLASH_DRIVERS ?= $(abspath MVII/flash)
all:
	bash build-j36-ultra.sh
mali:
	J36_JOBS="$(or $(J36_JOBS),$(patsubst -j%,%,$(filter -j%,$(MAKEFLAGS))),$(shell sysctl -n hw.logicalcpu 2>/dev/null || nproc))" bash build-j36-ultra.sh --mali
kernel:
	bash build-j36-ultra.sh --kernel-only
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
test-qualcomm:
	cd tools && $(GO) test $(if $(HOST_TOOL_TAGS),-tags '$(HOST_TOOL_TAGS)') ./internal/qdl/... ./internal/qdlcli/... ./cmd/mvii-flash
	python3 -m unittest discover -s device/alcatel-9006w/tests -v
alcatel-9006w:
	bash build-alcatel-9006w.sh $(ALCATEL_ARGS)
alcatel-kernel:
	bash build-alcatel-9006w.sh --kernel-only $(ALCATEL_ARGS)
firmware-check:
	cd tools && MVII_FLASH_DRIVERS="$(MVII_FLASH_DRIVERS)" go test -count=1 ./cmd/mvii-flash -run '^TestMTKFeedPayloadNeverMirrorsFlashToDRAM$$'

firmware:
	bash MVII/flash/build.sh
	mkdir -p build/package/update
	install -m 755 build/stage/mvii-flash/MVIIFlash.bin build/package/update/MVIIFlash.bin.new
	mv build/package/update/MVIIFlash.bin.new build/package/update/MVIIFlash.bin

.PHONY: lk
lk:
	bash MVII/lk/build.sh
