#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Summarize CompareDefaults output, keeping every detector row and stable signature."""

import argparse
from collections import Counter
import csv
import hashlib
import re
from pathlib import Path


HEADER = ("Class", "Method", "JVM descriptor", "Detector label", "Comparison")
CONTRACT = HEADER[:3] + ("Reference", "Behavior and limitations", "Test")
STATES = ("identical", "review", "unmatched")


def inventory(path, compared):
    result = {}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        if compared and tuple(next(reader, ())) != HEADER:
            raise ValueError(f"{path} has no comparison header")
        for index, row in enumerate(reader):
            if len(row) != 5 or not all(row):
                raise ValueError(f"Invalid detector row in {path} at line {reader.line_num}")
            if compared:
                owner, method, descriptor, label, state = row
                if state not in STATES:
                    raise ValueError(f"Unknown comparison result {state}")
            else:
                number, owner, method, descriptor, label = row
                if number != str(index):
                    raise ValueError(f"Invalid method ID at line {reader.line_num} in {path}")
                state = None
            key = owner, method, descriptor
            if key in result:
                raise ValueError(f"Duplicate method signature in {path} at line {reader.line_num}")
            result[key] = label, state
    if not result:
        raise ValueError(f"Empty inventory in {path}")
    return result


def write_rows(path, header, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def contracts_by_method(path):
    entries = {}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        if tuple(next(reader, ())) != CONTRACT:
            raise ValueError(f"{path} has no contract header")
        for row in reader:
            key = tuple(row[:3])
            if (len(row) != len(CONTRACT) or not all(x.strip() for x in row) or key in entries
                    or not re.fullmatch(r"[\w.$]+#test[\w$]+", row[-1])):
                raise ValueError(f"Invalid or duplicate contract at line {reader.line_num} in {path}")
            entries[key] = tuple(row[3:])
    return entries


def passed_calls(results, framework, raw):
    """Accept only complete runs and bind hit numbers to their reported signatures."""
    digest = hashlib.sha256(framework.read_bytes()).hexdigest()
    rows = [(*key, label) for key, (label, _) in raw.items()]
    names, passes = {}, {}
    started = finished = False
    active = None
    with results.open(encoding="utf-8", errors="replace") as stream:
        for number, line in enumerate(stream, 1):
            line = line.lstrip("\0").rstrip("\r\n")
            if not line.startswith("ATL-"):
                continue
            event, *fields = line.split("\t")
            if not started and event == "ATL-BUILD" and fields == [digest]:
                started = True
                continue
            if not started or finished:
                raise ValueError(f"Wrong framework or unexpected result at line {number}")
            if event == "ATL-TEST" and len(fields) == 1 and not active and fields[0] not in passes:
                active = fields[0]
            elif event == "ATL-NAME" and len(fields) == 5 and active:
                index = int(fields[0])
                if index in names or not 0 <= index < len(rows) or rows[index] != tuple(fields[1:]):
                    raise ValueError(f"Hit does not match the detector table at line {number}")
                names[index] = rows[index][:3]
            elif event == "ATL-PASS" and fields and fields[0] == active:
                try:
                    passes[active] = {names[int(k)] for k in fields[1:]}
                except KeyError as exc:
                    raise ValueError(f"Unidentified method at line {number}") from exc
                active = None
            elif event == "ATL-END" and not active and passes and fields == [str(len(passes)), "0"]:
                finished = True
            else:
                raise ValueError(f"Failed or malformed test run at line {number}: {line}")
    if not finished:
        raise ValueError("Incomplete contract run")
    return passes


def summarize(table, comparison, output, baseline=None, contracts=None, results=None, framework=None):
    raw = inventory(table, False)
    current = inventory(comparison, True)
    if list(raw) != list(current) or any(raw[k][0] != current[k][0] for k in raw):
        raise ValueError("Detector table and comparison do not refer to the same build")
    old = inventory(baseline, False) if baseline else None
    counts = Counter(state for _, state in current.values())
    checked = {}
    if any((contracts, results, framework)):
        if not all((contracts, results, framework)):
            raise ValueError("Contracts, test results and the instrumented framework are required together")
        entries = contracts_by_method(contracts)
        calls = passed_calls(results, framework, raw)
        for key, evidence in entries.items():
            if key not in current or current[key][1] == "identical":
                raise ValueError(f"Stale contract for {key}")
            if key in calls.get(evidence[-1], ()):
                checked[key] = evidence
    missing = len(current) - counts["identical"] - len(checked)
    output.mkdir(parents=True, exist_ok=False)
    (output / "stub-hits.tsv").write_bytes(table.read_bytes())
    (output / "comparison.tsv").write_bytes(comparison.read_bytes())
    if contracts:
        write_rows(output / "verified.tsv", CONTRACT, ((*key, *checked[key]) for key in sorted(checked)))
        (output / "results.tsv").write_text(
            "".join(line.lstrip("\0") + "\n" for line in results.read_text(errors="replace").splitlines()
                    if line.lstrip("\0").startswith("ATL-")), encoding="utf-8")
    write_rows(output / "unresolved.tsv", HEADER,
               ((*key, label, state) for key, (label, state) in current.items()
                if state != "identical" and key not in checked))
    groups = {}
    for key, (_, state) in current.items():
        package = ".".join(key[0].split(".")[:2])
        if key in checked:
            state = "verified"
        groups.setdefault(package, Counter())[state] += 1
    lines = ["# Android runtime coverage", "",
             f"**{missing:,} unresolved** out of {len(current):,} raw detector candidates.",
             f"{counts['identical']:,} match Android 16 bytecode for the same signature.",
             f"{counts['review']:,} differ from Android and {counts['unmatched']:,} lack a stable reference match.",
             f"Of these, {len(checked):,} have a documented contract and a matching call in a passing test.",
             "", "The inventory counts methods. It cannot measure application compatibility or missing APIs.",
             "Compiler numbering can change the signatures of anonymous classes.", ""]
    if old is not None:
        removed = old.keys() - current.keys()
        added = current.keys() - old.keys()
        write_rows(output / "removed.tsv", HEADER[:-1], ((*k, old[k][0]) for k in sorted(removed)))
        write_rows(output / "added.tsv", HEADER, ((*k, *current[k]) for k in sorted(added)))
        lines += [f"The baseline has {len(old):,} candidates. {len(removed):,} signatures left the table "
                  f"and {len(added):,} entered it.", ""]
    lines += ["| Package | Raw | Identical | Verified | Unresolved |",
              "| --- | ---: | ---: | ---: | ---: |"]
    def unresolved(name):
        return groups[name]["review"] + groups[name]["unmatched"]
    for name in sorted(groups, key=lambda p: (-unresolved(p), p)):
        group = groups[name]
        lines.append(f"| `{name}` | {sum(group.values())} | {group['identical']} | {group['verified']} "
                     f"| {unresolved(name)} |")
    lines += ["", "Each row in `stub-hits.tsv` maps to the same row in `comparison.tsv` after its header.",
              "Use `unresolved.tsv` to prioritize work. The detector instruments the full inventory.", ""]
    (output / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    return lines[2]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("comparison", type=Path)
    parser.add_argument("output", type=Path, help="New report directory")
    parser.add_argument("--baseline", type=Path, help="Earlier unmodified stub-hits.tsv")
    parser.add_argument("--contracts", type=Path, help="Reviewed contracts with exact JUnit test names")
    parser.add_argument("--results", type=Path, help="ContractRunner output for this build")
    parser.add_argument("--framework", type=Path, help="Instrumented api-impl.jar used by ContractRunner")
    print(summarize(**vars(parser.parse_args())))
