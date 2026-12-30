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
"""Condenses the measurements of the workflow "compare releases" into the data file of the results page.

    tools/results_page.py site/data/raw/2026-12-30_arm64-* --out site/data/arm64.json

Every folder has the files of one machine:

    releases.json   every S-CORE release, measured in turns, from: tools/ab.py compare --publish
    the others      all tests with the newest release, and the same exchange without mw::com, from:
                    tools/summarise_results.py

The page only draws. Every number on it is calculated here, from the raw files next to it, and none is typed by
hand. The script also prints the tables for README.md and docs/results-log.md.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

import ab
import summarise_results

# The comparison of the releases uses this test only: it sends a message without touching the payload, so nothing but
# the transfer is measured.
TRANSFER = "BM_PingPong_NoFill"

# What the two values on the page are called in the result files.
METRICS = {"p50": "rtt_p50_ns", "p99": "rtt_p99_ns"}

# The configurations of tools/ab.py in words.
CONFIGURATION_NAMES = {
    "single-handler": "one process, sleeping",
    "split-handler": "two processes, sleeping",
    "single-polling": "one process, polling",
    "split-polling": "two processes, polling",
}


# The exchange without mw::com that does the same kind of waiting as each configuration: (run, test).
WITHOUT_MW_COM = {
    "single-handler": ("single process", "BM_Baseline_Futex"),
    "split-handler": ("two processes", "BM_Baseline_UnixSocket"),
    "split-polling": ("two processes, polling", "BM_Baseline_Spin"),
}

# What the page says about a machine. Everything else is in the raw files.
MACHINE_CONTEXT = ("cpu_model", "num_cpus", "kernel", "compiler", "cpus_isolated", "score_communication",
                   "score_baselibs", "commit")


def microseconds(nanoseconds: float) -> float:
    return round(nanoseconds / 1000.0, 3)


def condense_releases(path: Path) -> dict:
    """What the page shows about one releases.json.

    {"split-polling": {"v1.0.0": {"p50": [µs for each size], "p50_all": µs, "p50_change": [mean, low, high],
                                  "p50_step": [mean, low, high], ... the same for p99}}}

    A change is measured against the first release, a step against the release before. Both are fractions (-0.5 is half
    the time) with their 95 % confidence interval. The first release has neither.
    """
    releases, results = ab.load(path)

    def change(values_by_size: list[dict], before: str, after: str) -> list[float]:
        changes = ab.change_over_all_sizes(values_by_size, before, after)
        if len(changes) < 3:
            raise SystemExit(f"{path}: too few rounds have both {before} and {after}, measure longer")
        return [round(value, 4) for value in ab.confidence_interval(list(changes.values()))]

    condensed: dict = {}
    for configuration in dict.fromkeys(result["configuration"] for result in results):
        chosen = [result for result in results if result["configuration"] == configuration]
        by_release: dict = {release: {} for release in releases}
        for name, metric in METRICS.items():
            # One entry for each payload size: {release: {round: value}}
            values_by_size = [values for (test, _), values in sorted(ab.tabulate(chosen, metric).items())
                              if test == TRANSFER]
            for index, release in enumerate(releases):
                medians = [statistics.median(values[release].values()) for values in values_by_size]
                entry = by_release[release]
                entry[name] = [microseconds(median) for median in medians]
                # The transfer takes the same time for every size, so one number can stand for all of them.
                entry[f"{name}_all"] = microseconds(statistics.fmean(medians))
                if index > 0:
                    entry[f"{name}_change"] = change(values_by_size, releases[0], release)
                    entry[f"{name}_step"] = change(values_by_size, releases[index - 1], release)
        condensed[configuration] = by_release
    return condensed


def condense_tests(paths: list[Path]) -> dict:
    """{"two processes": {"BM_PingPong_FullEcho": {"p50": [µs for each size], "p99": [...]}, ...}, ...}"""
    condensed: dict = {}
    for path in paths:
        raw = json.loads(path.read_text(encoding="utf-8"))
        context = raw["context"]
        run = context["topology"] + (", polling" if context["reception"] == "polling" else "")
        for test, data in summarise_results.summarise(raw, path.name).items():
            condensed.setdefault(run, {})[test] = {
                # A percentile is missing where there were too few round trips for it.
                name: [microseconds(row[metric]) if metric in row else None for row in data["rows"]]
                for name, metric in METRICS.items()
            }
    return condensed


def condense_machine(folder: Path, page_folder: Path) -> dict:
    """Everything the page says about one machine."""
    others = sorted(path for path in folder.glob("*.json") if path.name != "releases.json")
    releases, results = ab.load(folder / "releases.json")
    # Any result describes the machine. One of the newest release also names the commit and the versions.
    context = next(result["context"] for result in results if result["release"] == releases[-1])
    return {
        # Files of the page are addressed relative to the data file.
        "raw": [path.relative_to(page_folder).as_posix() for path in [folder / "releases.json", *others]],
        "context": {key: context[key] for key in MACHINE_CONTEXT if key in context},
        # Not the same for all configurations: polling does not use the real-time scheduler, see run_benchmark.sh.
        "scheduler": {result["configuration"]: result["context"].get("scheduler", "unknown") for result in results},
        "releases": condense_releases(folder / "releases.json"),
        "tests": condense_tests(others),
    }


def percent(change: list[float]) -> str:
    mean, low, high = (100.0 * value for value in change)
    return f"{mean:+.1f} % ({low:+.1f} … {high:+.1f})"


def span(values: list[float], unit: str, digits: int) -> str:
    """The smallest and the largest value: "17.6 … 23.3 µs"."""
    low, high = (f"{value:.{digits}f}" for value in (min(values), max(values)))
    return f"{low} {unit}" if low == high else f"{low} … {high} {unit}"


def summary(page: dict) -> str:
    """One table for all machines together, with the smallest and the largest value of them."""
    newest = page["releases"][-1]
    rows = []
    for configuration in page["machines"][0]["releases"]:
        machines = [machine["releases"][configuration] for machine in page["machines"]]
        digits = 2 if max(machine[newest]["p50_all"] for machine in machines) < 10 else 1
        run, test = WITHOUT_MW_COM[configuration]
        without = [machine["tests"][run][test]["p50"][0] for machine in page["machines"]]
        rows.append([CONFIGURATION_NAMES[configuration]] +
                    [span([machine[release]["p50_all"] for machine in machines], "µs", digits)
                     for release in page["releases"]] +
                    [span([100.0 * machine[newest]["p50_change"][0] for machine in machines], "%", 0),
                     span(without, "µs", digits)])
    return "\n".join(summarise_results.markdown_table(
        ["", *page["releases"], f"change to {newest}", "without mw::com"], rows))


def markdown(page: dict) -> str:
    """One table for every configuration: a row for each machine, a column for each release."""
    first, *others = page["releases"]
    lines = []
    for configuration in page["machines"][0]["releases"]:
        rows = []
        for number, machine in enumerate(page["machines"], start=1):
            by_release = machine["releases"][configuration]
            rows.append([f"{number}, {machine['context']['cpu_model']}", f"{by_release[first]['p50_all']:.2f} µs"] +
                        [f"{by_release[other]['p50_all']:.2f} µs, {percent(by_release[other]['p50_change'])}"
                         for other in others])
        lines += [f"**{CONFIGURATION_NAMES[configuration]}**", ""]
        lines += summarise_results.markdown_table(["Machine", first, *others], rows)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, nargs="+", help="the raw files of one machine")
    parser.add_argument("--out", type=Path, required=True, help="data file of the page, next to the folder raw/")
    args = parser.parse_args()

    releases, results = ab.load(args.folder[0] / "releases.json")
    rows = [row for row in results[0]["benchmarks"] if row["run_name"].startswith(TRANSFER + "/")]
    page = {
        "date": results[0]["context"]["date"][:10],
        "releases": releases,
        "rounds": max(result["round"] for result in results),
        "sizes": [{"bytes": size, "label": summarise_results.size_label(size)}
                  for size in sorted(int(row["payload_bytes"]) for row in rows)],
        "machines": [condense_machine(folder, args.out.parent) for folder in args.folder],
    }
    args.out.write_text(json.dumps(page, indent=1) + "\n", encoding="utf-8")
    # The same data as a script, so that the page also works when it is opened as a file.
    args.out.with_suffix(".js").write_text(f"window.ARM64_RESULTS = {json.dumps(page, indent=1)};\n",
                                           encoding="utf-8")
    print(summary(page))
    print(markdown(page))
    print(f"wrote {args.out} and {args.out.with_suffix('.js')}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
