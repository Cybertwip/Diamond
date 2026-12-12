#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Expose specific build failures without changing the build exit status."""
import argparse
import re
from collections import Counter
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
WARNING = re.compile(r"\bwarning(?:\[[\w-]+\])?\s*:|^W:\s", re.I)
ERROR = re.compile(
    r"\b(?:fatal error|error(?:\[\w+\])?)\s*:|^E:\s"
    r"|^BusyBox preparation failed:"
    r"|^(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception):\s"
    r"|No space left on device|Could not allocate block|undefined reference|cannot (?:find|open)\b"
    r"|segmentation fault|\b(?:CMake Error|Killed)\b",
    re.I,
)
PROJECT_FAILURE = re.compile(r"^(?:Diamond [\w.-]+|9006W|Apps image) build failed: .+", re.I)
CARGO_CACHE_MISS = re.compile(r"^error: no matching package named .+ found$", re.I)
WRAPPER = re.compile(
    r"^(?:subprocess\.CalledProcessError:|make(?:\[\d+\])?: \*\*\*|"
    r"ninja: build stopped|Error: Process completed)",
    re.I,
)
# Bound annotation and summary size, and don't preserve environment dumps.
MAX_DIAGNOSTICS = 8
MAX_LINE = 320


def collect(log):
    warnings = Counter()
    errors = {}
    project_failures = {}
    cargo_cache_miss = None
    wrapper = None
    for raw in log:
        line = ANSI.sub("", raw).strip()
        # Source printing and 'set -x' are not compiler diagnostics.
        if not line or line.startswith(("+", "|", "^", "note:")):
            continue
        line = line[:4096]
        if WARNING.search(line):
            warnings[line] += 1
        elif PROJECT_FAILURE.search(line):
            if len(project_failures) < MAX_DIAGNOSTICS:
                project_failures.setdefault(line, None)
        elif WRAPPER.search(line):
            wrapper = line
        elif CARGO_CACHE_MISS.search(line):
            # A successful online fetch may follow this speculative offline miss.
            # Keep it as a fallback, but do not rank it above a concrete failure.
            cargo_cache_miss = line
        elif ERROR.search(line) and len(errors) < MAX_DIAGNOSTICS:
            errors.setdefault(line, None)
    # Keep compiler diagnostics first, and reserve room for the project
    # wrapper's explanation if present.
    diagnostics = list(errors)[:MAX_DIAGNOSTICS - bool(project_failures)]
    diagnostics.extend(list(project_failures)[:MAX_DIAGNOSTICS - len(diagnostics)])
    fallback = cargo_cache_miss or wrapper
    return warnings, diagnostics or ([fallback] if fallback else [])


def annotation(text):
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def summarize(log, status, label="Firmware build", step="Build full firmware"):
    with log.open(encoding="utf-8", errors="replace") as stream:
        warnings, errors = collect(stream)
    title = "passed" if status == 0 else f"failed (exit {status})"
    lines = [f"### {label} {title}", "",
             f"Detected {sum(warnings.values())} warning lines ({len(warnings)} distinct). "
             f"The complete output remains in the **{step}** step."]
    if warnings:
        lines += ["", "Most frequent warnings:", ""]
        lines += [f"    ({count}×) {warning[:MAX_LINE]}"
                  for warning, count in warnings.most_common(MAX_DIAGNOSTICS)]
    if status:
        first = errors[0] if errors else "No specific diagnostic was detected. Open the build log."
        # This becomes a check annotation on the run, not just a console line.
        print(f"::error title={annotation(label)} failed::" + annotation(first[:MAX_LINE]), flush=True)
        if errors:
            lines += ["", "First detected build diagnostics:", "", *["    " + x[:MAX_LINE] for x in errors]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("status", type=int)
    parser.add_argument("summary", type=Path)
    parser.add_argument("--busybox", action="store_true")
    args = parser.parse_args()
    labels = ("BusyBox build", "Resolve and compile the current Debian BusyBox source") if args.busybox else ()
    report = summarize(args.log, args.status, *labels)
    with args.summary.open("a", encoding="utf-8") as stream:
        stream.write(report)


if __name__ == "__main__":
    main()
