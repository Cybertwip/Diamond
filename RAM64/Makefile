PYTHON ?= python3
.PHONY: all pack test check demo native serial app
all:
	$(PYTHON) build.py
pack:
	$(PYTHON) build.py --pack
test: all
	$(PYTHON) -m unittest discover -s tests -v
check: pack
	$(PYTHON) -m unittest discover -s tests -v
	cd .. && ./flash j36-ultra diamond --image build/ram64/j36-ultra/boot.img --dry-run
	cd .. && ./flash alcatel-pixi7 diamond --image build/ram64/alcatel-pixi7/boot.img --dry-run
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

.PHONY: release lk parked
lk:
	cd .. && LK_RAM64=1 bash MVII/lk/build.sh
	cd .. && ./flash j36-ultra lk --image build/ram64/lk/j36-ultra/ram64-lk.img --dry-run

parked: lk
	$(PYTHON) build.py --smp
	cd .. && cargo test --manifest-path MVII/lk/Cargo.toml --features ram64 --locked --target-dir build/stage/ram64-lk/cargo
	$(PYTHON) flash.py j36-ultra --smp
	$(PYTHON) flash.py alcatel-pixi7 --smp

release:
	$(PYTHON) build.py --release
	$(PYTHON) tests/test_boot.py
	$(PYTHON) tests/test_pool.py
	$(PYTHON) -m unittest discover -s tests -p test_flash.py
	$(PYTHON) -m unittest discover -s tests -p test_usb.py
	$(PYTHON) flash.py j36-ultra
	$(PYTHON) flash.py alcatel-pixi7
	$(PYTHON) flash.py joinet-j13
	cd .. && ./flash alcatel-pixi7 splash --image build/ram64/flash/alcatel-pixi7/splash.img --reboot --dry-run
