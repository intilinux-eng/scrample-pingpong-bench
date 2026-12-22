#!/usr/bin/env python3
# *******************************************************************************
# Copyright (c) 2026 Contributors to the Eclipse Foundation
#
# See the NOTICE file(s) distributed with this work for additional
# information regarding copyright ownership.
#
# This program and the accompanying materials are made available under the
# terms of the Apache License Version 2.0 which is available at
# https://www.apache.org/licenses/LICENSE-2.0
#
# SPDX-License-Identifier: Apache-2.0
"""Prints Markdown tables that compare the runs collected by tools/ab_benchmark.sh.

Usage:
    tools/compare_ab.py <directory> <baseline label> <other label> [...]

It reads <directory>/<label>.<round>.json. Every cell is the median over the rounds, with the lowest
and the highest round in brackets. A change is only printed as a percentage when the two ranges do not
overlap. Otherwise the difference is no bigger than what one version shows between its own rounds, and
the cell says "within noise". That is a rule of thumb for a handful of rounds, not a significance test.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

from summarise_results import size_label

METRICS = (
    ("real_time", "round trip, mean (µs)", 1.0, 2),
    ("oneway_p50_ns", "one-way p50 (µs)", 1e-3, 2),
    ("oneway_p99_ns", "one-way p99 (µs)", 1e-3, 2),
    ("oneway_p999_ns", "one-way p99.9 (µs)", 1e-3, 1),
)

# {(family, payload size): {metric: [one value per round]}}
Runs = dict[tuple[str, int], dict[str, list[float]]]


def load(directory: Path, label: str) -> Runs:
    # Labels may contain dots, so the round is matched as the last number and not with a glob alone.
    files = [p for p in directory.glob("*.json") if p.stem.rpartition(".")[0] == label]
    if not files:
        raise SystemExit(f"no results for '{label}' in {directory}")

    runs: Runs = {}
    for path in files:
        for entry in json.loads(path.read_text())["benchmarks"]:
            if entry.get("error_occurred"):
                raise SystemExit(f"{path}: {entry['name']} failed: {entry.get('error_message')}")
            if entry.get("run_type") != "iteration":
                continue
            if entry["time_unit"] != "us":
                raise SystemExit(f"{path}: expected microseconds, got '{entry['time_unit']}'")
            key = (entry["run_name"].split("/")[0], int(entry["payload_bytes"]))
            values = runs.setdefault(key, {name: [] for name, *_ in METRICS})
            for name, *_ in METRICS:
                values[name].append(entry[name])
    return runs


def cell(values: list[float], scale: float, digits: int) -> str:
    low, mid, high = (v * scale for v in (min(values), statistics.median(values), max(values)))
    return f"{mid:.{digits}f} [{low:.{digits}f}–{high:.{digits}f}]"


def change(baseline: list[float], other: list[float]) -> str:
    if min(len(baseline), len(other)) < 2:
        return "one round only"
    if min(other) <= max(baseline) and min(baseline) <= max(other):
        return "within noise"
    return f"{(statistics.median(other) / statistics.median(baseline) - 1) * 100:+.0f} %"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    parser.add_argument("labels", nargs="+", help="the first one is the baseline")
    args = parser.parse_args()
    if len(args.labels) < 2:
        parser.error("give at least two labels")

    results = {label: load(args.directory, label) for label in args.labels}
    baseline, *others = args.labels
    keys = sorted(results[baseline])
    for label in others:
        if sorted(results[label]) != keys:
            raise SystemExit(f"'{label}' and '{baseline}' did not run the same benchmarks")

    setup = args.directory / "setup.txt"
    if setup.exists():
        print(f"```text\n{setup.read_text().strip()}\n```\n")

    header = ["Payload", baseline]
    for label in others:
        header += [label, "change"]
    for family in dict.fromkeys(family for family, _ in keys):
        for name, title, scale, digits in METRICS:
            print(f"**{family}**, {title}\n")
            print("| " + " | ".join(header) + " |")
            print("|---" * len(header) + "|")
            for key in (k for k in keys if k[0] == family):
                reference = results[baseline][key][name]
                row = [size_label(key[1]), cell(reference, scale, digits)]
                for label in others:
                    values = results[label][key][name]
                    row += [cell(values, scale, digits), change(reference, values)]
                print("| " + " | ".join(row) + " |")
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
