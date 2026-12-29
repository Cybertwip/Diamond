#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the standalone JUnit runner and test selection for an isolated ATL runtime."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from inventory_report import contracts_by_method

HERE = Path(__file__).resolve().parent
ATL = HERE.parent.parent


def build(framework, core, junit, dx, output):
    contracts = contracts_by_method(HERE / "contracts.tsv")
    tests = sorted({entry[-1] for entry in contracts.values()})
    classes = sorted({test.split("#")[0] for test in tests})
    sources = [ATL / "test/api-impl" / (name.replace(".", "/") + ".java") for name in classes]
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as work:
        subprocess.run([
            "javac", "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options",
            "-bootclasspath", os.pathsep.join((str(core), str(junit))),
            "-classpath", str(framework), "-sourcepath",
            os.pathsep.join(str(ATL / src) for src in ("test/api-impl", "test/ghax", "src/ghax")),
            "-d", work, HERE / "ContractRunner.java", *sources,
        ], check=True)
        subprocess.run([
            "java", "-cp", dx, "com.android.dx.command.Main", "--dex", "--min-sdk-version=26",
            "--output=" + str(output / "test_runner.jar"), work,
        ], check=True)
    (output / "cases.txt").write_text("\n".join(tests) + "\n", encoding="utf-8")
    print(f"Built {len(tests)} tests in {len(classes)} classes for {len(contracts)} contracts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", type=Path, help="Uninstrumented hax.jar for javac")
    parser.add_argument("core", type=Path, help="core-all_classes.jar")
    parser.add_argument("junit", type=Path, help="core-junit_classes.jar")
    parser.add_argument("dx", type=Path, help="dx.jar from the Android runtime build")
    parser.add_argument("output", type=Path)
    build(**vars(parser.parse_args()))
