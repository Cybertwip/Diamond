PYTHON ?= python3
export PYTHONDONTWRITEBYTECODE := 1
export TMPDIR := $(abspath ../build/stage/ram64/tmp)

.PHONY: all pack test check demo native serial app
all:
	$(PYTHON) build.py
pack:
	$(PYTHON) build.py --pack
test: all
	$(PYTHON) -m unittest discover -s tests -v
check: pack
	$(PYTHON) -m unittest discover -s tests -v
	cd .. && ./flash j36-ultra diamond --image build/package/ram64/boards/j36-ultra/boot.img --dry-run
	cd .. && ./flash alcatel-pixi7 diamond --image build/package/ram64/boards/alcatel-pixi7/boot.img --dry-run
demo: all
	$(PYTHON) samples/solver.py --demo --open
native:
	$(PYTHON) build.py --native-only
	$(PYTHON) samples/solver.py --native --open
serial:
	$(PYTHON) samples/solver.py --open
APP_TARGETS ?= web
app:
	$(PYTHON) app/build.py $(APP_TARGETS)

LK_STAGE := build/stage/ram64/lk/j36-ultra
.PHONY: release lk stage-lk parked
stage-lk: | $(TMPDIR)
	cd .. && LK_RAM64=1 bash MVII/lk/build.sh $(LK_STAGE)
	cd .. && ./flash j36-ultra lk --image $(LK_STAGE)/ram64-lk.img --dry-run

lk: stage-lk
	mkdir -p ../build/package/ram64/boards/j36-ultra
	cp ../$(LK_STAGE)/ram64-lk.img ../build/package/ram64/boards/j36-ultra/
	@echo "USB auto-start also requires the matching RAM64 boot.img. Use make release for the pair."

parked: release

release: stage-lk
	$(PYTHON) build.py --release --j36-lk ../$(LK_STAGE)/ram64-lk.img
	cd .. && cargo test --manifest-path MVII/lk/Cargo.toml --features ram64 --locked --target-dir build/stage/ram64-lk/cargo
	$(PYTHON) tests/test_boot.py
	$(PYTHON) tests/test_pool.py
	$(PYTHON) -m unittest discover -s tests -p test_flash.py
	$(PYTHON) -m unittest discover -s tests -p test_usb.py
	$(PYTHON) -m unittest discover -s tests -p test_smp.py
	$(PYTHON) -m unittest discover -s tests -p test_pixi_park.py
	$(PYTHON) -m unittest discover -s tests -p test_panel.py
	$(PYTHON) -m unittest discover -s tests -p test_dhcp.py
	$(PYTHON) flash.py j36-ultra
	$(PYTHON) flash.py alcatel-pixi7
	$(PYTHON) flash.py joinet-j13
	cd .. && ./flash alcatel-pixi7 splash --image build/package/ram64/boards/alcatel-pixi7/splash.img --reboot --dry-run

.PHONY: bundle package
bundle: package
package: release
	$(PYTHON) app/build.py windows linux macos ios android
	$(PYTHON) app/check_packages.py

all pack native serial app: | $(TMPDIR)
$(TMPDIR):
	mkdir -p "$@"
