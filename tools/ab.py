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
"""Compares releases of mw::com: builds each one, measures them in alternation, and says which differences are real.

    tools/ab.py build                       compile three releases of tools/ab_versions.txt into ab/bin/
    tools/ab.py run                         measure them in alternated rounds, results in ab/runs/<time>/
    tools/ab.py compare ab/runs/<time>      print tables with confidence intervals

The three are the first release of the list, the newest one and the one before it. build and run also take other ones,
for example "tools/ab.py build 0.1.1 0.6.0", or "all". docs/06-comparing-releases.md explains the method and how to read
the tables.
"""

import argparse
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import NamedTuple

import summarise_results

ROOT = Path(__file__).resolve().parent.parent
AB = ROOT / "ab"  # everything that this tool creates: sources, executables, results. Not under version control
VERSIONS_FILE = ROOT / "tools" / "ab_versions.txt"
BENCHMARK_DIR = Path("src") / "benchmark"
TARGET = "score_pingpong_bench"
# What can be measured: <BENCH_MODE>-<BENCH_RECEPTION> of run_benchmark.sh, and the same in words.
CONFIGURATIONS = {
    "single-handler": "one process, sleeping",
    "split-handler": "two processes, sleeping",
    "single-polling": "one process, polling",
    "split-polling": "two processes, polling",
}
S_CORE_MODULES = ("score_communication", "score_baselibs")

# 97.5 % quantile of Student's t distribution for 1 to 30 degrees of freedom. With few rounds the scatter itself is only
# roughly known, and these factors widen the confidence interval to make up for it.
T_975 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
         2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


# --- build ----------------------------------------------------------------------------------------


def check_label(label: str) -> str:
    """Labels become names of folders, one of which is replaced by every build, so a path must not pass for one."""
    if not re.fullmatch(r"\w[\w.+-]*", label):
        raise SystemExit(f"'{label}' is not a label: use letters, digits and . _ + -")
    return label


class Release(NamedTuple):
    """A line of tools/ab_versions.txt."""

    label: str  # the version of score_communication
    commit: str  # of this repository, or "." for the working tree
    s_core: str = ""  # the S-CORE release that contains this version, if there is one


def read_versions() -> list[Release]:
    """All releases of tools/ab_versions.txt, oldest first."""
    lines = (line.split("#")[0].split() for line in VERSIONS_FILE.read_text(encoding="utf-8").splitlines())
    versions = [words for words in lines if words]
    if any(len(words) not in (2, 3) for words in versions):
        raise SystemExit(f"{VERSIONS_FILE}: every line needs a version and a commit, and may name an S-CORE release")
    return [Release(check_label(words[0]), *words[1:]) for words in versions]


def choose_releases(names: list[str]) -> list[Release]:
    """The releases with these names, oldest first. The first one is the reference. ["all"] stands for the whole list.

    Without names: the first release, the one before the newest, and the newest. A run with all of them takes longer
    with every release, and usually these three are enough. The one before the newest shows what the newest has changed.
    And because the first one is in every run, all runs can be compared through it, see history() in results_page.py.
    """
    versions = read_versions()
    if names == ["all"]:
        return versions
    if names:
        unknown = sorted(set(names) - {release.label for release in versions})
        if unknown:
            raise SystemExit(f"{VERSIONS_FILE} does not have {', '.join(unknown)}")
        return [release for release in versions if release.label in names]
    return versions if len(versions) <= 3 else [versions[0], *versions[-2:]]


def pinned_version(module_file: str, module: str) -> str:
    """The version of an S-CORE module that a MODULE.bazel asks for."""
    marker = f'bazel_dep(name = "{module}", version = "'
    if marker not in module_file:
        raise SystemExit(f"MODULE.bazel does not pin {module}")
    return module_file.split(marker)[1].split('"')[0]


def git(*arguments: str) -> bytes:
    """The output of a git command in this repository."""
    return subprocess.run(["git", "-C", str(ROOT), *arguments], check=True, stdout=subprocess.PIPE).stdout


def prepare_sources(label: str, commit: str) -> Path:
    """A copy of the repository at `commit`, but with the benchmark of the working tree."""
    if commit == ".":  # the newest release is the one that the working tree uses
        return ROOT
    tree = AB / "src" / label
    shutil.rmtree(tree, ignore_errors=True)  # Bazel's own output lives elsewhere, so this costs no rebuild
    tree.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(git("archive", commit))) as archive:
        archive.extractall(tree, filter="data")
    shutil.copytree(ROOT / BENCHMARK_DIR, tree / BENCHMARK_DIR, dirs_exist_ok=True)
    if (ROOT / "user.bazelrc").exists():  # settings for this machine, which every release needs
        shutil.copy2(ROOT / "user.bazelrc", tree)
    return tree


def build(args: argparse.Namespace) -> None:
    """Compiles the benchmark once for each release. ab/bin/<label>/ gets the executable and what it was made from."""
    harness = git("rev-parse", "--short", "HEAD").decode().strip()
    if git("status", "--porcelain", "--", str(BENCHMARK_DIR)):
        harness += "-modified"
    for label, commit, _ in choose_releases(args.releases):
        tree = prepare_sources(label, commit)
        module_file = (tree / "MODULE.bazel").read_text(encoding="utf-8")
        context = {"commit": harness, **{module: pinned_version(module_file, module) for module in S_CORE_MODULES}}
        if label != context["score_communication"]:
            raise SystemExit(f"{VERSIONS_FILE}: {commit} is not {label}, but {context['score_communication']}")
        print(f">> building {label} in {tree}", flush=True)
        subprocess.run(["bazel", "build", "-c", "opt", "--config=host", f"//{BENCHMARK_DIR}:{TARGET}"],
                       cwd=tree, check=True)
        folder = AB / "bin" / label
        folder.mkdir(parents=True, exist_ok=True)
        binary = folder / TARGET
        binary.unlink(missing_ok=True)  # Bazel's outputs are read-only, and so is a copy of one
        shutil.copy2(tree / "bazel-bin" / BENCHMARK_DIR / TARGET, binary)
        (folder / "context.json").write_text(json.dumps(context, indent=1) + "\n", encoding="utf-8")
        print(f">> {binary}: {context}", flush=True)


# --- run ------------------------------------------------------------------------------------------


def schedule(labels: list[str], rounds: int) -> list[list[str]]:
    """The order in which the releases run in each round.

    The starting release rotates, and every other block of rounds runs backwards. After 2 * len(labels) rounds
    each release has been in each position equally often, so a machine that slowly warms up favours nobody. With
    two or three releases, each has also followed each other one equally often.
    """
    orders = []
    for index in range(rounds):
        shift = index % len(labels)
        order = labels[shift:] + labels[:shift]
        orders.append(order[::-1] if (index // len(labels)) % 2 else order)
    return orders


def find_binaries(given: list[str] | None, names: list[str]) -> dict[str, Path]:
    """{label: executable}, from --binary if it was given and from ab/bin/ otherwise."""
    if given:
        pairs = [text.partition("=") for text in given]
        if any(not (label and path) for label, _, path in pairs):
            raise SystemExit("--binary needs <label>=<path>")
        return {check_label(label): Path(path).resolve() for label, _, path in pairs}
    return {release.label: AB / "bin" / release.label / TARGET for release in choose_releases(names)}


def wait_until_idle(limit_s: float) -> None:
    """A build leaves the machine busy and hot for minutes. The first rounds would pay for it."""
    deadline = time.monotonic() + limit_s
    while (load := os.getloadavg()[0]) >= 1.0:
        if time.monotonic() >= deadline:
            summarise_results.warn(f"the load average is {load:.1f}, so expect wide intervals")
            return
        print(f">> the load average is {load:.1f}, waiting until it is below 1", flush=True)
        time.sleep(min(10.0, limit_s))


def run(args: argparse.Namespace) -> None:
    """Measures all releases, round after round. Every measurement is a run of run_benchmark.sh with one result file:
    <results>/<configuration>/<label>/round-<number>.json"""
    binaries = find_binaries(args.binary, args.releases)
    if len(binaries) < 2:
        raise SystemExit("nothing to compare: at least two binaries are needed")
    for path in binaries.values():
        if not path.is_file():
            raise SystemExit(f"{path} is missing, run: tools/ab.py build {' '.join(args.releases)}")
    if args.rounds % (2 * len(binaries)):
        summarise_results.warn(f"the order is balanced only after a multiple of {2 * len(binaries)} rounds")

    results = args.out or AB / "runs" / time.strftime("%Y%m%dT%H%M%S")
    if results.exists():
        raise SystemExit(f"{results} exists already")
    results.mkdir(parents=True)
    # compare needs the order: the first release is the reference.
    (results / "releases.json").write_text(json.dumps(list(binaries)) + "\n", encoding="utf-8")
    wait_until_idle(args.settle)
    total = args.rounds * len(args.config) * len(binaries)
    done = 0
    for index, order in enumerate(schedule(list(binaries), args.rounds), start=1):
        for configuration in args.config:
            mode, reception = configuration.split("-")
            for label in order:
                # The executable does not know its S-CORE versions. build() wrote them next to it.
                context_file = binaries[label].parent / "context.json"
                context = json.loads(context_file.read_text(encoding="utf-8")) if context_file.is_file() else {}
                context["release"] = label
                out = results / configuration / label / f"round-{index:02d}.json"
                out.parent.mkdir(parents=True, exist_ok=True)
                environment = {
                    **os.environ, "BENCH_BINARY": str(binaries[label]), "BENCH_MODE": mode,
                    "BENCH_RECEPTION": reception, "BENCH_REPS": "1", "BENCH_OUT": str(out),
                    "BENCH_CONTEXT": ",".join(f"{key}={value}" for key, value in context.items()),
                }
                done += 1
                print(f">> {done}/{total}: round {index}, {configuration}, {label}", flush=True)
                command = [str(ROOT / BENCHMARK_DIR / "run_benchmark.sh"), f"--benchmark_filter={args.filter}",
                           f"--benchmark_min_time={args.min_time}s"]
                with open(results / "log.txt", "a", encoding="utf-8") as log:
                    status = subprocess.run(command, env=environment, stdout=log, stderr=log, check=False).returncode
                if status != 0:
                    raise SystemExit(f"the benchmark failed, see the end of {results / 'log.txt'}")
    print(f">> done. Now run: tools/ab.py compare {results}")


# --- compare --------------------------------------------------------------------------------------


def load(path: Path) -> tuple[list[str], list[dict]]:
    """The releases and the result files of a run, from its folder or from a file written with --publish."""
    if path.is_file():
        published = json.loads(path.read_text(encoding="utf-8"))
        return published["releases"], published["results"]
    results = []
    for file in sorted(path.glob("*/*/round-*.json")):
        raw = json.loads(file.read_text(encoding="utf-8"))
        results.append({
            "configuration": file.parts[-3], "release": file.parts[-2], "round": int(file.stem.split("-")[1]),
            "context": {key: value for key, value in raw["context"].items()
                        if key not in summarise_results.PRIVATE_CONTEXT},
            "benchmarks": [entry for entry in raw["benchmarks"] if entry["run_type"] == "iteration"],
        })
    if not results:
        raise SystemExit(f"no results in {path}")
    return json.loads((path / "releases.json").read_text(encoding="utf-8")), results


def tabulate(results: list[dict], metric: str) -> dict:
    """Sorts the values of one configuration: {(family, size): {release: {round: value}}}

    A family is a test, such as BM_PingPong_NoFill. A value is missing if there were too few round trips for it.
    """
    table: dict = {}
    for result in results:
        name = f"{result['release']}, round {result['round']}"
        for family, data in summarise_results.summarise(result, name).items():
            for row in data["rows"]:
                if metric in row:
                    releases = table.setdefault((family, row["bytes"]), {})
                    releases.setdefault(result["release"], {})[result["round"]] = row[metric]
    return table


def relative_change(reference: dict[int, float], other: dict[int, float]) -> dict[int, float]:
    """ln(other / reference) of every round that has both.

    Pairing by round removes what the whole round had in common, such as the temperature of the machine. The logarithm
    makes "half" and "double" equally large, which percentages (-50 % and +100 %) are not.
    """
    return {index: math.log(other[index] / reference[index]) for index in reference.keys() & other.keys()}


def t_975(degrees_of_freedom: int) -> float:
    """The 97.5 % quantile of Student's t distribution. Python's library does not have it."""
    if degrees_of_freedom <= len(T_975):
        return T_975[degrees_of_freedom - 1]
    # The first terms of the Cornish-Fisher series. From 31 on the error is below 0.0001.
    z, v = statistics.NormalDist().inv_cdf(0.975), degrees_of_freedom
    return z + (z**3 + z) / (4 * v) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * v**2)


def confidence_interval(changes: list[float]) -> tuple[float, float, float]:
    """Mean change with a 95 % confidence interval, as fractions: 0.05 is 5 % slower.

    `changes` are logarithms from relative_change(), one for each round. expm1() turns them back into fractions.
    """
    mean = statistics.fmean(changes)
    margin = t_975(len(changes) - 1) * statistics.stdev(changes) / math.sqrt(len(changes))
    return tuple(math.expm1(value) for value in (mean, mean - margin, mean + margin))


def signed(fraction: float) -> str:
    """A change in percent, without the unit: -0.072 becomes "−7.2", with a real minus sign."""
    text = f"{100.0 * fraction:+.1f}"
    return "0.0" if text in ("+0.0", "-0.0") else text.replace("-", "−")


def describe_interval(interval: tuple[float, float, float]) -> str:
    """The text for a table: "−7.2 % (−8.1 … −6.3)", with a ≈ in front if the interval contains zero."""
    mean, low, high = map(signed, interval)
    unclear = "≈ " if interval[1] <= 0.0 <= interval[2] else ""
    return f"{unclear}{mean} % ({low} … {high})"


def describe(changes: dict[int, float]) -> str:
    """The same for the changes of all rounds, from relative_change()."""
    if len(changes) < 3:
        return "too few rounds"
    return describe_interval(confidence_interval(list(changes.values())))


def change_over_all_sizes(values_by_size: list[dict], reference: str, release: str) -> dict[int, float]:
    """One number per round: the mean of relative_change() over the payload sizes.

    `values_by_size` has {release: {round: value}} for each size. The sizes of one round are not independent of each
    other, because they share the state of the machine. Counting them as separate observations would make the
    confidence interval look better than it is.
    """
    per_size = [relative_change(values[reference], values.get(release, {})) for values in values_by_size]
    rounds = set.intersection(*(set(changes) for changes in per_size))
    return {index: statistics.fmean(changes[index] for changes in per_size) for index in rounds}


def compare_configuration(releases: list[str], results: list[dict], metric: str) -> list[str]:
    """The Markdown table of one configuration and one metric, as a list of lines."""
    reference, *others = releases
    table = tabulate(results, metric)
    rows = []
    for family in dict.fromkeys(family for family, _ in table):
        name = family.removeprefix("BM_PingPong").removeprefix("_") or "PingPong"
        # The reference has no value where it has too few samples for the percentile.
        sizes = sorted(size for other, size in table if other == family and reference in table[other, size])
        for size in sizes:
            values = table[family, size]
            median = statistics.median(values[reference].values()) / 1000
            rows.append([name, summarise_results.size_label(size), f"{median:.2f} µs"] +
                        [describe(relative_change(values[reference], values.get(release, {}))) for release in others])
        if len(sizes) > 1:
            values_by_size = [table[family, size] for size in sizes]
            cells = [name, "all sizes", ""] + \
                    [describe(change_over_all_sizes(values_by_size, reference, release)) for release in others]
            rows.append([f"**{cell}**" if cell else "" for cell in cells])
    if not rows:
        return [f"No values for {metric}.", ""]
    return summarise_results.markdown_table(["Benchmark", "Payload", reference, *others], rows)


def describe_machine(results: list[dict]) -> str:
    """One line from the context that the benchmark writes into every result. It should name one machine only."""
    def values(key: str) -> str:
        return " / ".join(dict.fromkeys(str(result["context"].get(key, "unknown")) for result in results))

    return f"Machine: {values('cpu_model')}, kernel {values('kernel')}, isolated CPUs: {values('cpus_isolated')}."


def compare(args: argparse.Namespace) -> None:
    """Prints the tables, and with --publish also writes one file from which they can be printed again."""
    releases, results = load(args.run)
    rounds = max(result["round"] for result in results)
    print(describe_machine(results) + "\n")
    print(f"First column of values: median over {rounds} rounds. Others: change against it, with the 95 % confidence\n"
          "interval. Negative is faster. ≈ marks a change whose interval contains zero: no difference was shown.\n")
    if rounds < 6:
        summarise_results.warn(f"{rounds} rounds are few, the intervals will be wide")
    for configuration in dict.fromkeys(result["configuration"] for result in results):
        chosen = [result for result in results if result["configuration"] == configuration]
        for metric in args.metric:
            print(f"### {CONFIGURATIONS[configuration].capitalize()}: {metric}\n")
            print("\n".join(compare_configuration(releases, chosen, metric)))
    if args.publish:
        args.publish.parent.mkdir(parents=True, exist_ok=True)
        # One result on each line, so that a diff shows which ones have changed.
        lines = ",\n".join(json.dumps(result, separators=(",", ":")) for result in results)
        text = f'{{"releases": {json.dumps(releases)},\n"results": [\n{lines}\n]}}\n'
        args.publish.write_text(text, encoding="utf-8")
        print(f"wrote {args.publish}", file=sys.stderr)


# --- command line -----------------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)

    def add_releases(command: argparse.ArgumentParser) -> None:
        command.add_argument("releases", nargs="*", metavar="RELEASE", help="from tools/ab_versions.txt, or: all "
                             "(default: the first one, the one before the newest, and the newest)")

    command = commands.add_parser("build", help="compile releases of tools/ab_versions.txt")
    add_releases(command)
    command.set_defaults(function=build)

    command = commands.add_parser("run", help="measure the releases in alternated rounds")
    add_releases(command)
    command.add_argument("--rounds", type=int, default=12,
                         help="default: 12, about a quarter of an hour for three releases")
    command.add_argument("--config", action="append", choices=CONFIGURATIONS,
                         help="repeat for several (default: single-handler, split-handler, split-polling)")
    command.add_argument("--filter", default="BM_PingPong_NoFill/",
                         help="benchmarks to run (default: the transfer only)")
    command.add_argument("--min-time", type=float, default=0.5, help="seconds per payload size (default: 0.5)")
    command.add_argument("--settle", type=float, default=300.0, metavar="SECONDS",
                         help="wait at most this long for a load average below 1 before the first round (default: 300)")
    command.add_argument("--binary", action="append", metavar="LABEL=PATH",
                         help="measure these executables instead of ab/bin/, the reference first")
    command.add_argument("--out", type=Path, help="new folder for the results (default: ab/runs/<time>)")
    command.set_defaults(function=run)

    command = commands.add_parser("compare", help="print the differences with confidence intervals")
    command.add_argument("run", type=Path, help="folder of a run, or a file written with --publish")
    command.add_argument("--metric", action="append", help="repeat for several (default: rtt_p50_ns, rtt_p99_ns)")
    command.add_argument("--publish", type=Path, metavar="FILE",
                         help="also write all results to one file without host name and paths")
    command.set_defaults(function=compare)

    args = parser.parse_args()
    if args.function is run:
        args.config = args.config or ["single-handler", "split-handler", "split-polling"]
    if args.function is compare:
        args.metric = args.metric or ["rtt_p50_ns", "rtt_p99_ns"]
    args.function(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
