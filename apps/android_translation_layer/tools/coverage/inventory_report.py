#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Summarize CompareDefaults output, keeping every detector row and stable signature."""

import argparse
from collections import Counter
import csv
from pathlib import Path


HEADER = ("Class", "Method", "JVM descriptor", "Detector label", "Comparison")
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


def summarize(table, comparison, output, baseline=None):
    raw = inventory(table, False)
    current = inventory(comparison, True)
    if list(raw) != list(current) or any(raw[k][0] != current[k][0] for k in raw):
        raise ValueError("Detector table and comparison do not refer to the same build")
    old = inventory(baseline, False) if baseline else None
    counts = Counter(state for _, state in current.values())
    missing = counts["unmatched"] + counts["review"]
    output.mkdir(parents=True, exist_ok=False)
    (output / "stub-hits.tsv").write_bytes(table.read_bytes())
    (output / "comparison.tsv").write_bytes(comparison.read_bytes())
    write_rows(output / "unresolved.tsv", HEADER,
               ((*method, label, state) for method, (label, state) in current.items() if state != "identical"))
    groups = {}
    for (owner, _, _), (_, state) in current.items():
        package = ".".join(owner.split(".")[:2])
        groups.setdefault(package, Counter())[state] += 1
    lines = ["# Android runtime coverage", "",
             f"**{missing:,} unresolved** out of {len(current):,} raw detector candidates.",
             f"{counts['identical']:,} match Android 16 bytecode for the same signature.",
             f"{counts['review']:,} need a behavior check and {counts['unmatched']:,} lack a stable reference match.",
             "", "The inventory counts methods. It cannot measure application compatibility or missing APIs.",
             "Compiler numbering can change the signatures of anonymous classes.", ""]
    if old is not None:
        removed = old.keys() - current.keys()
        added = current.keys() - old.keys()
        write_rows(output / "removed.tsv", HEADER[:-1], ((*k, old[k][0]) for k in sorted(removed)))
        write_rows(output / "added.tsv", HEADER, ((*k, *current[k]) for k in sorted(added)))
        lines += [f"The baseline has {len(old):,} candidates. {len(removed):,} signatures left the table "
                  f"and {len(added):,} entered it.", ""]
    lines += ["| Package | Raw | Identical | Review | Unmatched | Unresolved |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    def unresolved(name):
        return groups[name]["review"] + groups[name]["unmatched"]
    for name in sorted(groups, key=lambda p: (-unresolved(p), p)):
        group = groups[name]
        lines.append(f"| `{name}` | {sum(group.values())} | {group['identical']} | {group['review']} "
                     f"| {group['unmatched']} | {unresolved(name)} |")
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
    print(summarize(**vars(parser.parse_args())))
