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
"""Makes the data file of the results page from the published result files.

    tools/results_page.py site/data/raw/<date>/machine-* --out site/data/results.json

Every folder has the files that tools/measure.sh has written into publish/ on one machine:

    releases.json                 every S-CORE release, measured in turns
    mwcom_*.json, baseline_*.json all tests with the newest release, and the same exchange without mw::com

The page only draws. Every number on it is calculated here, and none is typed by hand. The script also prints the
entry for docs/results-log.md. Its first table is the one in README.md.
"""

import argparse
import json
import math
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

# The test without mw::com that waits for a message in the same way as mw::com does in this configuration.
WITHOUT_MW_COM = {
    "single-handler": "BM_Baseline_Futex",
    "split-handler": "BM_Baseline_UnixSocket",
    "split-polling": "BM_Baseline_Spin",
}

# What the page says about a machine. Everything else is in the result files.
MACHINE_CONTEXT = ("cpu_model", "num_cpus", "kernel", "compiler", "cpus_isolated", "score_communication",
                   "score_baselibs", "commit")

# What has to be the same on all machines, or their results do not belong together.
SAME_EVERYWHERE = ("cpu_model", "num_cpus", "compiler", "commit")

# What a single machine shows may be a quirk of that machine.
FEWEST_MACHINES = 3


def microseconds(nanoseconds: float) -> float:
    return round(nanoseconds / 1000.0, 3)


def interval(changes: list[float]) -> list[float]:
    """[mean, low, high] as fractions, from logarithms: one for each round, or one for each machine."""
    return [round(value, 6) for value in ab.confidence_interval(changes)]


# --- condensing -------------------------------------------------------------------------------------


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
        return interval(list(changes.values()))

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
    """{"two processes, sleeping": {"BM_PingPong_FullEcho": {"p50": [µs for each size], "p99": [...]}, ...}, ...}"""
    condensed: dict = {}
    for path in paths:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for test, data in summarise_results.summarise(raw, path.name).items():
            condensed.setdefault(summarise_results.run_name(raw["context"]), {})[test] = {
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
        "scheduler": {result["configuration"]: result["context"]["scheduler"] for result in results},
        "fewest_round_trips": int(min(row["samples"] for result in results for row in result["benchmarks"])),
        "releases": condense_releases(folder / "releases.json"),
        "tests": condense_tests(others),
    }


def middle(values: list):
    """The median of numbers, or a structure with the medians of structures that are built alike."""
    if isinstance(values[0], dict):
        return {key: middle([value[key] for value in values]) for key in values[0]}
    if isinstance(values[0], list):
        return [middle(list(column)) for column in zip(*values, strict=True)]
    return None if None in values else round(statistics.median(values), 4)


def condense_all_machines(machines: list[dict]) -> dict:
    """What the charts and the text of the page show, in the same form as for one machine.

    A time is the median of all machines, so that no single one decides. A change is the mean of all machines, and in
    its confidence interval every machine counts as one observation.
    """
    combined = middle([{"releases": machine["releases"], "tests": machine["tests"]} for machine in machines])
    for configuration, by_release in combined["releases"].items():
        for release, entry in by_release.items():
            for key in entry:
                if key.endswith(("_change", "_step")):
                    entry[key] = interval([math.log1p(machine["releases"][configuration][release][key][0])
                                           for machine in machines])
    return combined


def condense(folders: list[Path], page_folder: Path) -> dict:
    """The whole data file. Refuses machines that cannot be compared with each other."""
    if len(folders) < FEWEST_MACHINES:
        raise SystemExit(f"{len(folders)} machines are not enough, at least {FEWEST_MACHINES} are needed")
    releases, results = ab.load(folders[0] / "releases.json")
    machines = [condense_machine(folder, page_folder) for folder in folders]
    for key in SAME_EVERYWHERE:
        values = {str(machine["context"].get(key)) for machine in machines}
        if len(values) > 1:
            raise SystemExit(f"these results do not belong together, {key} differs: {', '.join(sorted(values))}")
    return {
        "date": results[0]["context"]["date"][:10],
        "releases": releases,
        "rounds": max(result["round"] for result in results),
        "sizes": [{"bytes": size, "label": summarise_results.size_label(size)}
                  for size in sorted(int(row["payload_bytes"]) for row in results[0]["benchmarks"]
                                     if row["run_name"].startswith(TRANSFER + "/"))],
        "all_machines": condense_all_machines(machines),
        "machines": machines,
    }


# --- text for docs/results-log.md and README.md -----------------------------------------------------


def percent_range(fractions: list[float]) -> str:
    """The smallest and the largest change of all machines: "−9.1 … −7.8 %"."""
    low, high = (f"{100.0 * value:+.1f}".replace("-", "−") for value in (min(fractions), max(fractions)))
    return f"{low} %" if low == high else f"{low} … {high} %"


def summary(page: dict) -> str:
    """One table for all machines together: the median of their times, and the range of their changes."""
    newest = page["releases"][-1]
    rows = []
    for configuration, by_release in page["all_machines"]["releases"].items():
        name = ab.CONFIGURATIONS[configuration]
        without = page["all_machines"]["tests"][name][WITHOUT_MW_COM[configuration]]["p50"][0]
        digits = 1 if by_release[newest]["p50_all"] >= 10 else 2
        rows.append([name.capitalize()] +
                    [f"{by_release[release]['p50_all']:.{digits}f} µs" for release in page["releases"]] +
                    [percent_range([machine["releases"][configuration][newest]["p50_change"][0]
                                    for machine in page["machines"]]),
                     f"{without:.{digits}f} µs"])
    return "\n".join(summarise_results.markdown_table(
        ["Round trip", *page["releases"], f"change to {newest}", "without mw::com"], rows))


def log_entry(page: dict, page_folder: Path) -> str:
    """The entry for docs/results-log.md, except for what only a human can write: the observations."""
    first, *others = page["releases"]
    machines, context = page["machines"], page["machines"][0]["context"]
    kernels = sorted({machine["context"]["kernel"] for machine in machines})
    fewest = min(machine["fewest_round_trips"] for machine in machines)
    facts = {
        "Commit": f"`{context['commit']}`",
        "Machines": f"{len(machines)} of GitHub's ARM64 machines: {context['num_cpus']} CPUs, {context['cpu_model']}",
        "Kernel": f"{', '.join(kernels)}, isolated CPUs: {context['cpus_isolated']}",
        "Compiler": f"{context['compiler']}, `-c opt`",
        "Scheduler": "; ".join(f"{ab.CONFIGURATIONS[configuration]}: {scheduler}"
                               for configuration, scheduler in machines[0]["scheduler"].items()),
        "Method": f"`tools/measure.sh`: {page['rounds']} rounds, at least {fewest:,} round trips for every value",
        "Raw data": ", ".join(f"[machine {number}]({(page_folder / machine['raw'][0]).parent.as_posix()})"
                              for number, machine in enumerate(machines, start=1)),
    }
    lines = [f"## {page['date']}, {len(machines)} × {context['cpu_model']}", "", "| | |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in facts.items()]
    lines += ["", "All machines together: the median of their times, and the range of their changes.", ""]
    lines += [summary(page)]
    lines += [f"Each machine on its own, with the change against {first} and its 95 % confidence interval. In the last",
              "row every machine counts as one observation.", ""]
    for configuration in machines[0]["releases"]:
        rows = []
        for name, machine in [*enumerate(machines, start=1), ("all", page["all_machines"])]:
            reference, *newer = (machine["releases"][configuration][release] for release in page["releases"])
            rows.append([str(name), f"{reference['p50_all']:.2f} µs"] +
                        [f"{entry['p50_all']:.2f} µs, {ab.describe_interval(entry['p50_change'])}" for entry in newer])
        lines += [f"**{ab.CONFIGURATIONS[configuration].capitalize()}**", ""]
        lines += summarise_results.markdown_table(["Machine", first, *others], rows)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, nargs="+", help="the published files of one machine")
    parser.add_argument("--out", type=Path, required=True, help="data file of the page, next to the folder raw/")
    args = parser.parse_args()

    page = condense(args.folder, args.out.parent)
    text = json.dumps(page, indent=1)
    args.out.write_text(text + "\n", encoding="utf-8")
    # The same data as a script, so that the page also works when it is opened as a file.
    script = args.out.with_suffix(".js")
    script.write_text(f"window.RESULTS = {text};\n", encoding="utf-8")
    print(f"wrote {args.out} and {script}", file=sys.stderr)
    # The links in the log start from docs/, the folder next to site/.
    print(log_entry(page, Path("..") / args.out.parent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
