PYTHON ?= python3
.PHONY: all pack test check demo native serial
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

.PHONY: release
release:
	$(PYTHON) build.py --release
	$(PYTHON) tests/test_boot.py
	$(PYTHON) flash.py j36-ultra
	$(PYTHON) flash.py alcatel-pixi7
	$(PYTHON) flash.py joinet-j13
