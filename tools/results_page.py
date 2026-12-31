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
"""Calculates everything that the results page and the README show, from the raw files of all published runs.

    tools/results_page.py    write site/data/results.json, the same as results.js, and the numbers in README.md

Every run has a folder in site/data/raw/ that is named after its date. In it is a folder for each machine, with the
files that tools/measure.sh has written into publish/ there:

    releases.json                 three releases or more, measured in turns
    mwcom_*.json, baseline_*.json all tests with the newest release, and the same exchange without mw::com

site/data/changes/ has no releases, but single changes of mw::com that were measured on their own, see CHANGES.

No measured number on the page or in the README is typed by hand. The sentences around the numbers are. What they rely
on is in unsupported_statements(). tools/publish_run.py adds a run.
"""

import argparse
import calendar
import itertools
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import NamedTuple

import ab
import summarise_results

DATA = ab.ROOT / "site" / "data"
README = ab.ROOT / "README.md"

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



class Change(NamedTuple):
    """One change of score_communication. A release has hundreds of them. To see what a single one does, the code right
    before it and right after it was measured, like two releases. docs/06-comparing-releases.md says how."""

    name: str
    path: str  # where it is on GitHub
    release: str  # the first one that has it
    folder: str  # in site/data/changes/. It has a file like releases.json for each machine
    after: str  # what the state after the change is called there. It follows the state before


COMMUNICATION = "https://github.com/eclipse-score/communication/"
CHANGES = (
    Change("7c2fbec6", "commit/7c2fbec6db780ffb08d19849a7f5250f479e2b0e", "0.1.2", "7c2fbec6", "0.1.1+7c2fbec6"),
    Change("#218", "pull/218", "0.2.0", "218-and-268", "8aa05cde"),
    Change("#268", "pull/268", "0.3.0", "218-and-268", "ec30cd28"),
)


def microseconds(nanoseconds: float) -> float:
    return round(nanoseconds / 1000.0, 3)


def interval(changes: list[float]) -> list[float]:
    """[mean, low, high] as fractions, from logarithms: one for each round, or one for each machine."""
    return [round(value, 6) for value in ab.confidence_interval(changes)]


def for_tables(releases: list[str]) -> list[str]:
    """The tables of the page have room for three releases: the first one, the one before the newest, and the newest."""
    return releases if len(releases) <= 3 else [releases[0], *releases[-2:]]


# --- one machine ------------------------------------------------------------------------------------


def load_releases(path: Path) -> tuple[list[str], list[dict]]:
    """The releases and the results of a releases.json, with the versions of score_communication as their names.

    The first published run used the names of the S-CORE releases instead, such as v1.0.0.
    """
    names, results = ab.load(path)
    versions = {result["release"]: result["context"]["score_communication"] for result in results}
    renamed = [{**result, "release": versions[result["release"]]} for result in results]
    return [versions[name] for name in names], renamed


def condense_releases(releases: list[str], results: list[dict]) -> dict:
    """What the page shows about the releases.json of one machine.

    {"split-polling": {"0.8.0": {"p50": [µs for each size], "p50_all": µs, "p50_change": [mean, low, high],
                                 "p50_step": [mean, low, high], ... the same for p99}}}

    A change is measured against the first release, a step against the release before. Both are fractions (-0.5 is half
    the time) with their 95 % confidence interval. The first release has neither.
    """
    def change(values_by_size: list[dict], before: str, after: str) -> list[float]:
        changes = ab.change_over_all_sizes(values_by_size, before, after)
        if len(changes) < 3:
            raise SystemExit(f"too few rounds have both {before} and {after}, measure longer")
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


def condense_changes(releases: list[str], results: list[dict]) -> dict:
    """How much faster or slower each release was on this machine, for history().

    {"split-polling": {"0.8.0": [change against the first release, change against the one before it]}}, both of the
    median and as logarithms. A run can have more releases than the tables of the page have room for. This has all.
    """
    condensed: dict = {}
    for configuration in dict.fromkeys(result["configuration"] for result in results):
        chosen = [result for result in results if result["configuration"] == configuration]
        values_by_size = [values for (test, _), values in ab.tabulate(chosen, METRICS["p50"]).items()
                          if test == TRANSFER]
        condensed[configuration] = {
            release: [statistics.fmean(ab.change_over_all_sizes(values_by_size, other, release).values())
                      for other in (releases[0], before)]
            for before, release in itertools.pairwise(releases)}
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


def condense_machine(folder: Path) -> dict:
    """Everything the page says about one machine."""
    others = sorted(path for path in folder.glob("*.json") if path.name != "releases.json")
    everything = load_releases(folder / "releases.json")
    releases = for_tables(everything[0])
    results = [result for result in everything[1] if result["release"] in releases]
    # Any result describes the machine. One of the newest release also names the commit and the versions.
    context = next(result["context"] for result in results if result["release"] == releases[-1])
    return {
        # Links of the page start from the folder data/, which has raw/, and in it a folder for the run.
        "raw": [Path("raw", *path.parts[-3:]).as_posix() for path in [folder / "releases.json", *others]],
        "context": {key: context[key] for key in MACHINE_CONTEXT if key in context},
        # Not the same for all configurations: polling does not use the real-time scheduler, see run_benchmark.sh.
        "scheduler": {result["configuration"]: result["context"]["scheduler"] for result in results},
        "fewest_round_trips": int(min(row["samples"] for result in results for row in result["benchmarks"])),
        "releases": condense_releases(releases, results),
        "tests": condense_tests(others),
        "changes": condense_changes(*everything),
    }


# --- one run ----------------------------------------------------------------------------------------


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


def condense_run(run: Path) -> dict:
    """What the page shows about the run in this folder. Refuses machines that cannot be compared with each other."""
    folders = sorted(run.glob("machine-*"), key=lambda folder: int(folder.name.removeprefix("machine-")))
    if len(folders) < FEWEST_MACHINES:
        raise SystemExit(f"{run}: {len(folders)} machines are not enough, at least {FEWEST_MACHINES} are needed")
    machines = [condense_machine(folder) for folder in folders]
    for key in SAME_EVERYWHERE:
        values = {str(machine["context"].get(key)) for machine in machines}
        if len(values) > 1:
            raise SystemExit(f"{run}: these results do not belong together, {key} differs: {', '.join(sorted(values))}")
    releases, results = load_releases(folders[0] / "releases.json")
    return {
        "date": results[0]["context"]["date"][:10],
        "releases": for_tables(releases),
        "all_releases": releases,
        "baselibs": {result["release"]: result["context"]["score_baselibs"] for result in results},
        "rounds": max(result["round"] for result in results),
        "sizes": [{"bytes": size, "label": summarise_results.size_label(size)}
                  for size in sorted(int(row["payload_bytes"]) for row in results[0]["benchmarks"]
                                     if row["run_name"].startswith(TRANSFER + "/"))],
        "all_machines": condense_all_machines(machines),
        "machines": machines,
    }


# --- all runs ---------------------------------------------------------------------------------------


def history(runs: list[dict], s_core: dict[str, str]) -> list[dict]:
    """How every release that was ever measured compares with the first one, oldest release first.

    Most runs measure three releases only. But the first one is always among them, so every machine of every run has
    compared its releases with the same one. That is why machines of different runs can be counted together here: every
    machine that has measured a release counts as one observation.

    Times in microseconds of different runs cannot be compared like this. One run may simply have got slower machines.

    A step says what a release has changed against the one before it. It counts only machines that have measured both,
    so it can be missing, and it is more exact than the difference between two changes.
    """
    first = runs[0]["all_releases"][0]
    dates: dict = {}  # {release: when it was measured for the first time}
    for run in runs:
        if run["all_releases"][0] != first:
            raise SystemExit(f"the run of {run['date']} compares with {run['all_releases'][0]} and not with {first}")
        for release in run["all_releases"]:
            dates.setdefault(release, run["date"])
    releases = sorted(dates, key=lambda version: [int(number) for number in version.split(".")])

    changes: dict = {release: {} for release in releases}  # {release: {configuration: [a logarithm for each machine]}}
    steps: dict = {release: {} for release in releases}
    for run in runs:
        neighbours = set(itertools.pairwise(releases)) & set(itertools.pairwise(run["all_releases"]))
        for machine in run["machines"]:
            for configuration, by_release in machine["changes"].items():
                for before, release in itertools.pairwise(run["all_releases"]):
                    change, step = by_release[release]
                    changes[release].setdefault(configuration, []).append(change)
                    if (before, release) in neighbours:
                        steps[release].setdefault(configuration, []).append(step)
    return [{"release": release, "s_core": s_core.get(release, ""), "measured": dates[release],
             "machines": sum(len(run["machines"]) for run in runs if release in run["all_releases"]),
             "change": {name: interval(values) for name, values in changes[release].items()},
             "step": {name: interval(values) for name, values in steps[release].items()}} for release in releases]


def single_changes(folder: Path) -> list[dict]:
    """What the CHANGES have done, all machines together. Empty if there are no results in this folder."""
    found = []
    for change in CHANGES:
        machines = [condense_changes(*load_releases(path)) for path in sorted((folder / change.folder).glob("*.json"))]
        if machines:
            found.append({
                "name": change.name, "url": COMMUNICATION + change.path, "release": change.release,
                "machines": len(machines),
                # The second value is the change against the state before, see condense_changes().
                "change": {configuration: interval([machine[configuration][change.after][1] for machine in machines])
                           for configuration in machines[0]}})
    return found


# --- numbers in the text ----------------------------------------------------------------------------


def us(value: float) -> str:
    """Three digits say enough: 1.04 µs, 23.5 µs, 631 µs. The space between number and unit does not break."""
    return f"{value:.{0 if value >= 100 else 1 if value >= 10 else 2}f}\u00a0µs"


def in_words(count: int) -> str:
    """6 becomes "six", as one writes it in a sentence."""
    words = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    return words[count] if count < len(words) else str(count)


def percent_range(fractions: list[float]) -> str:
    """The smallest and the largest change of all machines: "−9.1 … −7.8 %"."""
    low, high = ab.signed(min(fractions)), ab.signed(max(fractions))
    return f"{low} %" if low == high else f"{low} … {high} %"


def summary(page: dict) -> str:
    """One table for all machines of a run together: the median of their times, and the range of their changes."""
    first, *_, newest = page["releases"]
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
        ["Round trip", *page["releases"], f"{newest} against {first}", "without mw::com"], rows)).rstrip()


def step_in_words(step: list[float]) -> str:
    """The change from one release to the next: "2.0 % faster", or "no difference shown" if zero is in the interval."""
    mean, low, high = step
    if low <= 0.0 <= high:
        return "no difference shown"
    return f"{100.0 * abs(mean):.1f} % {'faster' if mean < 0 else 'slower'}"


def newest_step(page: dict) -> str:
    """What the newest release has changed, for a sentence that starts with "The newest one, compared with ...:".

    From all machines of all runs that have measured it. One run alone sees a difference now and then that is not there.
    """
    where = {"single-handler": "in one process that sleeps", "split-handler": "in two processes that sleep",
             "split-polling": "in two processes that poll"}
    places: dict = {}  # {"no difference shown": ["in one process that sleeps", ...]}
    for configuration, step in page["history"][-1]["step"].items():
        places.setdefault(step_in_words(step), []).append(where[configuration])
    if list(places) == ["no difference shown"]:
        return "no difference shown, neither when sleeping nor when polling"
    return ", ".join(f"{change} {' and '.join(names)}" for change, names in places.items())


def s_core_names(page: dict) -> str:
    """Which S-CORE release contains which of the releases on the page, as a sentence without the full stop."""
    names = {entry["release"]: entry["s_core"] for entry in page["history"]}
    newest = page["releases"][-1]
    contained = [f"{names[release]} contains {release}" for release in page["releases"] if names[release]]
    return "S-CORE " + ", ".join(contained) + ("" if names[newest] else f", and {newest} is newer")


def key_figures(page: dict) -> dict[str, float]:
    """The numbers in µs that the text of the page and of the README is about, for the newest release."""
    first, *_, newest = page["releases"]
    times, tests = page["all_machines"]["releases"], page["all_machines"]["tests"]
    sleeping, polling = times["split-handler"], times["split-polling"]
    without = tests["two processes, sleeping"]
    figures = {
        "sleeping": sleeping[newest]["p50_all"],
        "polling": polling[newest]["p50_all"],
        "copying": without["BM_PingPong_FullEcho"]["p50"][-1],
        "socket": without["BM_Baseline_UnixSocket"]["p50"][0],
        "futex": without["BM_Baseline_Futex"]["p50"][0],
        "saved-single": times["single-handler"][first]["p50_all"] - times["single-handler"][newest]["p50_all"],
        "saved-split": sleeping[first]["p50_all"] - sleeping[newest]["p50_all"],
        "saved-polling": polling[first]["p50_all"] - polling[newest]["p50_all"],
    }
    return {**figures, "added": figures["sleeping"] - figures["socket"]}


def spread(page: dict) -> float:
    """By how much the slowest message size differs from the fastest one, with the newest release: 0.01 is 1 %."""
    newest = page["releases"][-1]
    sizes = [page["all_machines"]["releases"][name][newest]["p50"] for name in ("split-handler", "split-polling")]
    return max(max(times) / min(times) - 1.0 for times in sizes)


def share_of_changes(page: dict) -> float:
    """How much of the speed-up since the first release comes from the CHANGES, when polling: 0.9 is 90 %.

    Three times 20 % faster is not 60 % faster, but the logarithms can be added.
    """
    if not page["changes"]:
        return 1.0
    saved = sum(math.log1p(change["change"]["split-polling"][0]) for change in page["changes"])
    return saved / math.log1p(page["history"][-1]["change"]["split-polling"][0])


def unsupported_statements(page: dict) -> list[str]:
    """What the typed sentences of the page and of the README claim, but the numbers of the newest run do not show.

    The list is empty as long as all is well. If it is not, someone has to change the text. publish_run.py says so.
    """
    newest = page["releases"][-1]
    figures = key_figures(page)
    saved = [figures[name] for name in ("saved-single", "saved-split", "saved-polling")]
    statements = {
        "A big message takes as long as a small one.": spread(page) < 0.05,
        "Waking up takes much longer than the message.": figures["sleeping"] > 10.0 * figures["polling"],
        "Most of the wake-up is Linux, mw::com adds only a few microseconds.":
            figures["added"] < min(10.0, figures["socket"]),
        "A futex is quicker than the socket that mw::com uses.": figures["futex"] < figures["socket"],
        "The releases got faster since the first one.":
            all(by_release[newest]["p50_change"][2] < 0.0 for by_release in page["all_machines"]["releases"].values()),
        "In microseconds, sleeping and polling have gained about the same.": 0.0 < max(saved) < 2.0 * min(saved),
        "Three changes in mw::com made most of the difference.": share_of_changes(page) > 0.5,
    }
    return [statement for statement, is_true in statements.items() if not is_true]


def text_values(page: dict) -> dict[str, str]:
    """Everything that is filled into the text of the page and of the README, by name."""
    first, newest, before = page["releases"][0], page["releases"][-1], page["releases"][-2]
    figures = key_figures(page)
    saved = [figures[name] for name in ("saved-single", "saved-split", "saved-polling")]
    context = page["machines"][0]["context"]
    kernels = sorted({".".join(machine["context"]["kernel"].split(".")[:2]) for machine in page["machines"]})
    count = len(page["machines"])
    year, month, day = (int(part) for part in page["date"].split("-"))
    trips = min(machine["fewest_round_trips"] for machine in page["machines"]) // 1000 * 1000
    return {
        **{name: us(value) for name, value in figures.items()},
        "first": first, "before": before, "newest": newest,
        "newest-step": newest_step(page),
        "newest-machines": in_words(page["history"][-1]["machines"]),
        "s-core": s_core_names(page),
        "saved": f"{min(saved):.1f} to {max(saved):.1f}\u00a0µs",
        "spread": f"{math.ceil(100.0 * spread(page))}\u00a0%",
        "times-slower": str(int(figures["sleeping"] / figures["polling"])),
        "results": f"\n\n{summary(page)}\n\n",
        "count": str(count),
        "machines": in_words(count),
        "cpu": context["cpu_model"],
        "kernel": " and ".join(kernels),
        "compiler": ".".join(context["compiler"].split(".")[:2]),
        "commit": context["commit"],
        "rounds": str(page["rounds"]),
        "trips": f"{trips:,}".replace(",", "\u00a0"),
        "date": f"{day} {calendar.month_name[month]} {year}",
    }


def fill_in(text: str, values: dict[str, str]) -> str:
    """The text with new values between the marks <!--=name--> and <!--/-->. GitHub does not show the marks."""
    def new_value(marked: re.Match) -> str:
        if marked["name"] not in values:
            raise SystemExit(f"the text asks for a value '{marked['name']}', which does not exist")
        return f"<!--={marked['name']}-->{values[marked['name']]}<!--/-->".replace("\u00a0", " ")

    return re.sub(r"<!--=(?P<name>[\w-]+)-->.*?<!--/-->", new_value, text, flags=re.DOTALL)


# --- files ------------------------------------------------------------------------------------------


def calculate(raw: Path, last: str | None = None) -> dict:
    """The content of the data file: the newest run, the history over all runs, and the values for the text.

    With `last`, the name of a run, it is what the file had in it before the later runs came.
    """
    folders = sorted(path for path in raw.iterdir() if path.is_dir() and (last is None or path.name <= last))
    runs = [condense_run(folder) for folder in folders]
    page = runs[-1]
    s_core = {release.label: release.s_core for release in ab.read_versions()}
    page["history"] = history(runs, s_core)
    page["changes"] = single_changes(raw.parent / "changes")
    page["text"] = text_values(page)
    # For tools/publish_run.py and not for the page: what this run alone says about all its releases, and which of them
    # no earlier run has measured.
    page["this_run"] = history([page], s_core)
    page["new_releases"] = sorted(set(page["all_releases"]).difference(*(run["all_releases"] for run in runs[:-1])))
    for machine in page["machines"]:
        del machine["changes"]
    return page


def page_data(page: dict) -> dict:
    """The part of calculate() that the page needs."""
    return {key: value for key, value in page.items() if key not in ("all_releases", "this_run", "new_releases")}


def write(page: dict) -> None:
    """Writes the data file of the page, and the numbers in the README."""
    text = json.dumps(page_data(page), indent=1, ensure_ascii=False)
    (DATA / "results.json").write_text(text + "\n", encoding="utf-8")
    # The same data as a script, so that the page also works when it is opened as a file.
    (DATA / "results.js").write_text(f"window.RESULTS = {text};\n", encoding="utf-8")
    README.write_text(fill_in(README.read_text(encoding="utf-8"), page["text"]), encoding="utf-8")


def main() -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    page = calculate(DATA / "raw")
    write(page)
    for statement in unsupported_statements(page):
        summarise_results.warn(f"the text says something that the numbers do not show: {statement}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
