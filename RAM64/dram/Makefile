PYTHON ?= python3
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: all test
all:
	$(PYTHON) build.py

test: all
	$(PYTHON) tests/check.py
