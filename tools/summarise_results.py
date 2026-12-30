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
"""Condenses the result files of the benchmarks into tables and into one data file.

The tables are for docs/results-log.md. The data file is what the page about the laptop run (site/laptop.html) reads. The
main page has a tool of its own, tools/results_page.py.

Usage:
    tools/summarise_results.py --label "single process" single.json [baseline_single.json ...] \
                               --label "two processes"  split.json  [baseline_split.json ...] \
                               --machine "..." --out site/data/results.json

Every --label starts a run and takes one or more result files of that run, for example the one of
score_pingpong_bench and the one of ipc_baseline_bench. How the repetitions are combined:

  *_max_ns     the largest value of all repetitions. A worst case is a worst case: the median of five
               maxima would hide the four bad ones, or the one that matters.
  *_min_ns     the smallest value of all repetitions.
  everything   the median over the repetitions. The median is used rather than the mean because one
  else         disturbed repetition (an interrupt storm, a frequency change) would drag a mean along,
               while the median ignores it.

A percentile is dropped when a repetition has fewer than ten samples beyond it, that is fewer than
1 000 samples for the p99 and 10 000 for the p99.9. New result files already leave it out
(src/benchmark/latency_stats.h); the check here is for older ones.

The script also prints Markdown tables, ready to paste into docs/results-log.md, and copies the result
files to raw/ next to --out, so that everyone can check the published numbers. The copies do not contain
the host name and the path of the executable.
"""

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

# Context that identifies the person or the machine rather than the measurement.
PRIVATE_CONTEXT = ("host_name", "executable")

# Context that matters for interpreting the numbers, in the order in which the page shows it.
PUBLIC_CONTEXT = (
    "date", "topology", "transport", "reception", "listeners_in_process", "listener_processes",
    "score_communication", "score_baselibs", "commit",
    "cpu_model", "num_cpus", "mhz_per_cpu", "caches", "kernel", "preempt_rt", "clocksource",
    "scheduler", "memory_locked", "cpus_allowed", "reflector_cpu", "cpus_isolated", "cpus_nohz_full",
    "governor", "energy_preference", "cpu_scaling_enabled", "load_avg",
    "compiler", "library_version", "library_build_type", "slot_capacity_bytes",
)

# Samples per repetition that a percentile needs so that ten of them lie beyond it.
SAMPLES_NEEDED = {"_p50_ns": 20, "_p99_ns": 1_000, "_p999_ns": 10_000}

# Google Benchmark's default --benchmark_min_time. Only used to estimate a sample count that an old result
# file does not contain.
DEFAULT_MIN_TIME_S = 0.5

UNIT_IN_US = {"ns": 1e-3, "us": 1.0, "ms": 1e3, "s": 1e6}


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def size_label(size: int) -> str:
    """4096 becomes "4 KiB"."""
    if size == 0:
        return "none"
    if size >= 1 << 20:
        return f"{size / (1 << 20):g} MiB"
    if size >= 1 << 10:
        return f"{size / (1 << 10):g} KiB"
    return f"{size} B"


def counters_of(entry: dict) -> dict:
    """The measured values of one row, with the names that the current benchmark uses.

    Until December 2026 the benchmark reported half the round trip as "one-way latency". Doubling those
    values gives back exactly the round-trip values: halving every sample halves every percentile.
    """
    counters = {
        key: value for key, value in entry.items()
        if key.endswith(("_ns", "_pct")) or key in ("samples", "wall_round_trips_per_sec")
    }
    if "oneway_p50_ns" in entry:
        for name in ("min", "mean", "p50", "p99", "p999", "max"):
            counters[f"rtt_{name}_ns"] = 2.0 * counters.pop(f"oneway_{name}_ns")
        counters["rtt_stddev_ns"] = 2.0 * counters.pop("jitter_stddev_ns")
        counters.pop("jitter_peak_to_peak_ns", None)
        if entry["run_type"] == "iteration":
            # In a row of aggregates this field is the number of repetitions, not of round trips.
            counters["samples"] = entry["iterations"]
    return counters


def drop_unsupported_percentiles(row: dict) -> None:
    """Removes the percentiles for which there were too few round trips, see the text at the top."""
    for key in list(row):
        for suffix, needed in SAMPLES_NEEDED.items():
            if key.endswith(suffix) and row["samples"] < needed:
                del row[key]


def combine_repetitions(entries: list[dict]) -> dict:
    """One row out of the rows of all repetitions of a benchmark at one payload size."""
    rows = [counters_of(entry) for entry in entries]
    combined = {}
    for key in rows[0]:
        values = [row[key] for row in rows if key in row]
        if key.endswith("_max_ns"):
            combined[key] = max(values)
        elif key.endswith("_min_ns"):
            combined[key] = min(values)
        else:
            combined[key] = statistics.median(values)
    combined["samples"] = int(combined["samples"])
    combined["repetitions"] = len(rows)
    return combined


def use_aggregate(entry: dict) -> dict:
    """The best that can be had from Google Benchmark's own median row, without the repetitions."""
    row = counters_of(entry)
    for key in list(row):
        if key.endswith(("_max_ns", "_min_ns")):
            del row[key]  # the median of the extremes says nothing about the extremes
    if "samples" not in row:
        row["samples"] = DEFAULT_MIN_TIME_S * 1e6 / (entry["real_time"] * UNIT_IN_US[entry["time_unit"]])
        row["samples_estimated"] = True
    row["samples"] = int(row["samples"])
    row["repetitions"] = int(entry["repetitions"])
    return row


def summarise(raw: dict, name: str) -> dict:
    """{"BM_...": {"rows": [...], "big_o": ..., "rms": ...}} for one result file."""
    repetitions: dict[str, dict[int, list[dict]]] = {}
    medians: dict[str, dict[int, dict]] = {}
    fits: dict[str, dict] = {}

    for entry in raw["benchmarks"]:
        family = entry["run_name"].split("/")[0]
        if entry.get("error_occurred"):
            raise SystemExit(f"{name}: {entry['name']} failed: {entry.get('error_message')}")
        if entry.get("run_type") == "iteration":
            repetitions.setdefault(family, {}).setdefault(int(entry["payload_bytes"]), []).append(entry)
        elif entry.get("aggregate_name") == "median":
            medians.setdefault(family, {})[int(entry["payload_bytes"])] = entry
        elif entry.get("aggregate_name") == "BigO":
            fits.setdefault(family, {})["big_o"] = entry["big_o"]
        elif entry.get("aggregate_name") == "RMS":
            fits.setdefault(family, {})["rms"] = entry["rms"]

    if not repetitions:
        warn(f"{name} contains aggregates only, so the worst case of all repetitions is lost, and sample counts "
             f"marked with ~ are estimates for the default measuring time of {DEFAULT_MIN_TIME_S} s. "
             "Do not use --benchmark_report_aggregates_only.")

    benchmarks = {}
    for family in repetitions or medians:
        rows = []
        for size, found in sorted((repetitions or medians)[family].items()):
            if repetitions:
                row = combine_repetitions(found)
                times = [entry["real_time"] * UNIT_IN_US[entry["time_unit"]] for entry in found]
                cpus = {entry.get("label", "") for entry in found}
            else:
                row = use_aggregate(found)
                times = [found["real_time"] * UNIT_IN_US[found["time_unit"]]]
                cpus = {found.get("label", "")}
            drop_unsupported_percentiles(row)
            # The mean round trip of each repetition, as Google Benchmark reports it.
            row["rtt_us"] = statistics.median(times)
            if len(cpus) == 1 and "" not in cpus:
                row["cpus"] = cpus.pop()
            rows.append({"bytes": size, "label": size_label(size), **row})
        benchmarks[family] = {"rows": rows, **fits.get(family, {})}
    return benchmarks


def check_context(context: dict, benchmarks: dict, name: str) -> None:
    """Warns about results that cannot mean what they seem to mean."""
    if "transport" in context and "mw::com" in context["transport"].split("(")[0] and \
            "score_communication" not in context:
        warn(f"{name} does not say which version of S-CORE it measured. src/benchmark/run_benchmark.sh records it.")
    for family, data in benchmarks.items():
        for row in data["rows"]:
            if row.get("ping_cross_cpu_pct") == 0 and row.get("pong_cross_cpu_pct") == 0:
                warn(f"{name}: in {family} at {row['label']} all threads shared one CPU ({row.get('cpus')}). "
                     "That measures context switches, not messages between two cores, see docs/04.")
                return


# --- tables -----------------------------------------------------------------------------------------


def microseconds(row: dict, key: str) -> str:
    return f"{row[key] / 1000:.2f}" if key in row else "–"


def percent(row: dict, key: str) -> str:
    return f"{row[key]:.0f} %" if key in row else "–"


def markdown_table(head: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + \
           ["| " + " | ".join(cells) + " |" for cells in rows] + [""]


def markdown(label: str, run: dict) -> str:
    """Two tables for every benchmark of a run: the round trips, and the two directions on their own."""
    out = [f"### {label}", ""]
    for family, data in run["benchmarks"].items():
        rows = data["rows"]
        fit = f", fitted complexity {data['big_o']}, RMS {data['rms'] * 100:.0f} %" if "rms" in data else ""
        out += [f"**{family}**{fit}", ""]
        out += markdown_table(
            ["Payload", "RTT mean (µs)", "p50", "p99", "p99.9", "max", "stddev", "samples × repetitions"],
            [[row["label"], f"{row['rtt_us']:.2f}"] +
             [microseconds(row, f"rtt_{name}_ns") for name in ("p50", "p99", "p999", "max", "stddev")] +
             [("~" if row.get("samples_estimated") else "") + f"{row['samples']} × {row['repetitions']}"]
             for row in rows])
        if "ping_p50_ns" in rows[0]:
            out += markdown_table(
                ["Payload", "ping p50 (µs)", "ping p99", "turnaround p50", "pong p50", "pong p99", "Send() p50",
                 "changed CPU, ping / pong"],
                [[row["label"]] +
                 [microseconds(row, key) for key in ("ping_p50_ns", "ping_p99_ns", "turnaround_p50_ns",
                                                     "pong_p50_ns", "pong_p99_ns", "send_call_p50_ns")] +
                 [f"{percent(row, 'ping_cross_cpu_pct')} / {percent(row, 'pong_cross_cpu_pct')}"]
                 for row in rows])
    return "\n".join(out)


# --- published copies of the result files -----------------------------------------------------------


def raw_name(path: Path, context: dict) -> str:
    """The name of the published copy. It starts with the date unless the name has a time stamp already."""
    if re.search(r"\d{8}T\d{6}", path.stem):
        return path.name
    return f"{context['date'][:10]}_{path.name}"


def write_raw(raw: dict, path: Path) -> None:
    """Writes a result file without private context. One line per row keeps it small and easy to diff."""
    context = {key: value for key, value in raw["context"].items() if key not in PRIVATE_CONTEXT}
    rows = ",\n".join(json.dumps(entry, separators=(",", ":")) for entry in raw["benchmarks"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{{"context": {json.dumps(context, indent=1)},\n"benchmarks": [\n{rows}\n]}}\n', encoding="utf-8")


# --- command line -----------------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", action="append", required=True, nargs="+", metavar=("NAME", "FILE"),
                        help="name of a run, then its result files")
    parser.add_argument("--machine", default="", help="free-text machine description")
    parser.add_argument("--setup", default="", help="free-text description of the run setup")
    parser.add_argument("--commit", default="", help="git commit of the measured code")
    parser.add_argument("--date", default="", help="date of the run (default: from the first file)")
    parser.add_argument("--no-raw", action="store_true", help="do not copy the result files to raw/ next to --out")
    parser.add_argument("--out", type=Path, required=True, help="output JSON for the page")
    args = parser.parse_args()

    runs = []
    for label, *files in args.label:
        if not files:
            parser.error(f"--label '{label}' needs at least one file")
        run = {"label": label, "context": {}, "benchmarks": {}, "raw": []}
        for path in map(Path, files):
            raw = json.loads(path.read_text(encoding="utf-8"))
            benchmarks = summarise(raw, path.name)
            check_context(raw["context"], benchmarks, path.name)
            duplicates = run["benchmarks"].keys() & benchmarks.keys()
            if duplicates:
                parser.error(f"{path.name} repeats {', '.join(sorted(duplicates))} of run '{label}'")
            run["benchmarks"].update(benchmarks)
            if not run["context"]:
                run["context"] = {key: raw["context"][key] for key in PUBLIC_CONTEXT if key in raw["context"]}
            if not args.no_raw:
                copy = args.out.parent / "raw" / raw_name(path, raw["context"])
                write_raw(raw, copy)
                run["raw"].append(f"raw/{copy.name}")
                print(f"wrote {copy}", file=sys.stderr)
        runs.append(run)
        print(markdown(label, run))

    page_data = {
        "date": args.date or runs[0]["context"].get("date", "")[:10],
        "commit": args.commit or runs[0]["context"].get("commit", ""),
        "machine": args.machine,
        "setup": args.setup,
        "runs": runs,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(page_data, indent=1) + "\n", encoding="utf-8")
    # The same data as a script, so the page renders synchronously and also works from file://.
    js_out = args.out.with_suffix(".js")
    js_out.write_text("window.PINGPONG_RESULTS = " + json.dumps(page_data, indent=1) + ";\n", encoding="utf-8")
    print(f"wrote {args.out} and {js_out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
