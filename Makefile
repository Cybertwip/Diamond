.PHONY: all kernel dtb tools firmware-check firmware mali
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
	cd tools && go build -trimpath -o ../build/package/tools/ ./cmd/...
	install -m 755 tools/mixos-debug.py build/package/tools/mixos-debug
firmware-check:
	cd tools && MVII_FLASH_DRIVERS="$(MVII_FLASH_DRIVERS)" go test -count=1 ./cmd/mvii-flash -run '^TestMTKFeedPayloadNeverMirrorsFlashToDRAM$$'

firmware:
	bash MVII/flash/build.sh

.PHONY: lk
lk:
	bash MVII/lk/build.sh
