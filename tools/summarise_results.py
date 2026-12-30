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
# *******************************************************************************
"""Turns the result files of the two benchmarks into tables.

    tools/summarise_results.py benchmark_results/*.json
    tools/summarise_results.py --publish <folder> <file> ...

The second form also writes copies of the files that can be published, without the host name and the path of the
executable.

A test is usually repeated several times (BENCH_REPS). This is how the repetitions become one row:

  max         the largest value of all repetitions. A worst case is a worst case: the median of five maxima would
              hide the four bad ones, or the one that matters.
  min         the smallest value of all repetitions.
  the rest    the median. One disturbed repetition would drag a mean along, the median ignores it.

A percentile is missing ("–") where there were too few round trips for it, see src/benchmark/latency_stats.h.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

# Context that identifies the person or the machine rather than the measurement. It is never published.
PRIVATE_CONTEXT = ("host_name", "executable")

UNIT_IN_US = {"ns": 1e-3, "us": 1.0, "ms": 1e3, "s": 1e6}


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


# --- reading a result file --------------------------------------------------------------------------


def size_label(size: int) -> str:
    """4096 becomes "4 KiB"."""
    if size == 0:
        return "none"
    if size >= 1 << 20:
        return f"{size / (1 << 20):g} MiB"
    if size >= 1 << 10:
        return f"{size / (1 << 10):g} KiB"
    return f"{size} B"


def run_name(context: dict) -> str:
    """What was measured, in words: "two processes, sleeping"."""
    waiting = "polling" if context["reception"] == "polling" else "sleeping"
    return f"{context['topology']}, {waiting}"


def combine_repetitions(entries: list[dict]) -> dict:
    """One row out of the rows of all repetitions of a test at one payload size."""
    rows = [{key: value for key, value in entry.items()
             if key.endswith(("_ns", "_pct")) or key in ("samples", "wall_round_trips_per_sec")} for entry in entries]
    combined: dict = {"repetitions": len(rows)}
    for key in rows[0]:
        if not all(key in row for row in rows):
            continue  # a percentile that not every repetition had enough round trips for
        values = [row[key] for row in rows]
        if key.endswith("_max_ns"):
            combined[key] = max(values)
        elif key.endswith("_min_ns"):
            combined[key] = min(values)
        else:
            combined[key] = statistics.median(values)
    combined["samples"] = int(combined["samples"])
    # The mean round trip of each repetition, as Google Benchmark reports it.
    combined["rtt_us"] = statistics.median(entry["real_time"] * UNIT_IN_US[entry["time_unit"]] for entry in entries)
    cpus = {entry.get("label", "") for entry in entries}
    if len(cpus) == 1 and "" not in cpus:
        combined["cpus"] = cpus.pop()  # "cpus 2 > 3 > 2", if it was the same every time
    return combined


def summarise(raw: dict, name: str) -> dict:
    """{"BM_...": {"rows": [one for each payload size], "big_o": ..., "rms": ...}} for one result file."""
    repetitions: dict[str, dict[int, list[dict]]] = {}
    fits: dict[str, dict] = {}
    for entry in raw["benchmarks"]:
        test = entry["run_name"].split("/")[0]
        if entry.get("error_occurred"):
            raise SystemExit(f"{name}: {entry['name']} failed: {entry.get('error_message')}")
        if entry["run_type"] == "iteration":
            repetitions.setdefault(test, {}).setdefault(int(entry["payload_bytes"]), []).append(entry)
        elif entry["aggregate_name"] == "BigO":
            fits.setdefault(test, {})["big_o"] = entry["big_o"]
        elif entry["aggregate_name"] == "RMS":
            fits.setdefault(test, {})["rms"] = entry["rms"]
    if raw["benchmarks"] and not repetitions:
        raise SystemExit(f"{name} has no single repetitions. Do not use --benchmark_report_aggregates_only")
    return {test: {"rows": [{"bytes": size, "label": size_label(size), **combine_repetitions(entries)}
                            for size, entries in sorted(by_size.items())], **fits.get(test, {})}
            for test, by_size in repetitions.items()}


def check(context: dict, tests: dict, name: str) -> None:
    """Warns about results that do not mean what they seem to mean."""
    if context["transport"].startswith("score::mw::com") and "score_communication" not in context:
        warn(f"{name} does not say which version of S-CORE it measured. src/benchmark/run_benchmark.sh records it.")
    for test, data in tests.items():
        for row in data["rows"]:
            if row["ping_cross_cpu_pct"] == 0 and row["pong_cross_cpu_pct"] == 0:
                warn(f"{name}: in {test} at {row['label']} all threads shared one CPU ({row.get('cpus')}). "
                     "That measures context switches, not messages between two cores, see docs/04.")
                return


# --- writing ----------------------------------------------------------------------------------------


def microseconds(row: dict, key: str) -> str:
    return f"{row[key] / 1000:.2f}" if key in row else "–"


def percent(row: dict, key: str) -> str:
    return f"{row[key]:.0f} %" if key in row else "–"


def markdown_table(head: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + \
           ["| " + " | ".join(cells) + " |" for cells in rows] + [""]


def markdown(context: dict, tests: dict) -> str:
    """Two tables for every test: the round trips, and the two directions on their own."""
    lines = [f"### {run_name(context).capitalize()}: {context['transport']}", ""]
    for test, data in tests.items():
        rows = data["rows"]
        fit = f", fitted complexity {data['big_o']}, RMS {data['rms'] * 100:.0f} %" if "rms" in data else ""
        lines += [f"**{test}**{fit}", ""]
        lines += markdown_table(
            ["Payload", "RTT mean (µs)", "p50", "p99", "p99.9", "max", "stddev", "samples × repetitions"],
            [[row["label"], f"{row['rtt_us']:.2f}"] +
             [microseconds(row, f"rtt_{name}_ns") for name in ("p50", "p99", "p999", "max", "stddev")] +
             [f"{row['samples']} × {row['repetitions']}"] for row in rows])
        lines += markdown_table(
            ["Payload", "ping p50 (µs)", "ping p99", "turnaround p50", "pong p50", "pong p99", "Send() p50",
             "changed CPU, ping / pong"],
            [[row["label"]] +
             [microseconds(row, key) for key in ("ping_p50_ns", "ping_p99_ns", "turnaround_p50_ns", "pong_p50_ns",
                                                 "pong_p99_ns", "send_call_p50_ns")] +
             [f"{percent(row, 'ping_cross_cpu_pct')} / {percent(row, 'pong_cross_cpu_pct')}"] for row in rows])
    return "\n".join(lines)


def write_copy(raw: dict, path: Path) -> None:
    """Writes a result file without private context. One line per row keeps it small and easy to compare."""
    context = {key: value for key, value in raw["context"].items() if key not in PRIVATE_CONTEXT}
    rows = ",\n".join(json.dumps(entry, separators=(",", ":")) for entry in raw["benchmarks"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{{"context": {json.dumps(context, indent=1)},\n"benchmarks": [\n{rows}\n]}}\n', encoding="utf-8")
    print(f"wrote {path}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path, nargs="+", help="JSON file written by src/benchmark/run_benchmark.sh")
    parser.add_argument("--publish", type=Path, metavar="FOLDER", help="also write copies that can be published")
    args = parser.parse_args()
    for path in args.file:
        raw = json.loads(path.read_text(encoding="utf-8"))
        tests = summarise(raw, path.name)
        check(raw["context"], tests, path.name)
        print(markdown(raw["context"], tests))
        if args.publish:
            write_copy(raw, args.publish / path.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
