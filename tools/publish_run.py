#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Adds a run to the published results.

    tools/publish_run.py <folder>         the results of tools/measure.sh, in folders called machine-1, machine-2, ...
    tools/publish_run.py --notes <run>    print the text for the GitHub release of a published run, such as 2026-12-30

The first form does everything that a new run needs:

  - it copies the result files to site/data/raw/<date>/,
  - calculates the data of the results page and the numbers in README.md again, see tools/results_page.py,
  - writes an entry into docs/results-log.md,
  - and prints the text for the pull request.

What is printed starts with the title, then comes an empty line and then the text. The workflows measure.yml and
release.yml use this tool. docs/06-comparing-releases.md explains how a run gets published.
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

import ab
import results_page
import summarise_results

LOG = ab.ROOT / "docs" / "results-log.md"
PAGE_URL = "https://intilinux-eng.github.io/scrample-pingpong-bench/"


# --- text -------------------------------------------------------------------------------------------


def newest_change(page: dict) -> str:
    """The first question about a new release: what has it changed? As a table, all machines together."""
    *_, before, newest = page["releases"]
    rows = [[ab.CONFIGURATIONS[configuration].capitalize(), ab.describe_interval(by_release[newest]["p50_step"]),
             results_page.step_in_words(by_release[newest]["p50_step"])]
            for configuration, by_release in page["all_machines"]["releases"].items()]
    return "\n".join(summarise_results.markdown_table(["Round trip", f"{newest} against {before}", "in words"], rows))


def subject(page: dict) -> str:
    """What a run is about, for titles: the newest release, or from which one to which one if it has many of them."""
    first, *_, newest = page["all_releases"]
    return f"communication {newest}" if len(page["all_releases"]) <= 3 else f"communication {first} to {newest}"


def every_release(page: dict) -> str:
    """All releases of a run that has more of them than the other tables show. Empty for the usual run with three."""
    if len(page["all_releases"]) <= len(page["releases"]):
        return ""
    first, *others = page["this_run"]
    columns = {name: words.capitalize() for name, words in ab.CONFIGURATIONS.items() if name in others[0]["change"]}
    lines = []
    for key, title in (("change", f"All {len(page['all_releases'])} releases of this run, against {first['release']}:"),
                       ("step", "What each release has changed, against the one before it:")):
        rows = [[f"{entry['release']}{f' (S-CORE {name})' if (name := entry['s_core']) else ''}",
                 *(ab.describe_interval(entry[key][configuration]) for configuration in columns)] for entry in others]
        lines += [title, "", *summarise_results.markdown_table(["Release", *columns.values()], rows)]
    return "\n".join([*lines, ""])


def explanation(page: dict) -> str:
    """What someone has to know who sees nothing but the two tables."""
    return (f"{len(page['machines'])} machines with the same processor, {page['machines'][0]['context']['cpu_model']}, "
            f"have measured these releases in turns. The first table has the mean change with its 95 % confidence "
            f"interval, and ≈ where that contains zero. The second one has the median of the times, and the smallest "
            f"and the largest change on a machine. {page['text']['s-core']}.")


def pull_request(page: dict, run_url: str | None) -> str:
    """Title and text of the pull request with this run."""
    newest = page["releases"][-1]
    title = f"Results for {subject(page)}"
    if len(page["all_releases"]) > len(page["releases"]):
        reason = "One run with all these releases shows which of them has changed what."
    elif newest in page["new_releases"]:
        reason = f"communication {newest} is out, and this is how it compares."
    else:
        title = f"New results of {page['date']}"
        reason = f"communication {newest} was measured again."
    unsupported = results_page.unsupported_statements(page)
    if unsupported:
        check = ("**The text does not fit these numbers any more.** Please change it in `README.md` and "
                 "`site/index.html`. This is no longer true:\n\n" + "\n".join(f"- {claim}" for claim in unsupported))
    else:
        check = "The tool has checked the sentences in the README and on the page. They still fit the numbers."
    look = "Do the numbers look plausible? A big change deserves a second run and a look at the changes in mw::com."
    after = f"After the merge the [results page]({PAGE_URL}) shows this run, and a GitHub release keeps its raw files."
    lines = [title, "", reason, "", newest_change(page), results_page.summary(page), "", explanation(page), "",
             every_release(page) + "### Before you merge", "", look, "", check, "", after]
    if run_url:
        lines += ["", f"Measured by [this run]({run_url}) of the workflow `measure`."]
    return "\n".join(lines)


def notes(page: dict, run: str) -> str:
    """Title and text of the GitHub release with the raw files of this run."""
    title = f"{subject(page)}, measured on {page['text']['date']}"
    more = (f"The [results page]({PAGE_URL}) explains all this with charts. The attached archive has everything that "
            f"was measured. It is the same as `site/data/raw/{run}` in the repository.")
    return "\n".join([title, "", newest_change(page), results_page.summary(page), "", explanation(page), "",
                      every_release(page) + more])


def log_entry(page: dict, run: str, run_url: str | None) -> str:
    """The entry for docs/results-log.md."""
    first, *others = page["releases"]
    machines, context = page["machines"], page["machines"][0]["context"]
    kernels = sorted({machine["context"]["kernel"] for machine in machines})
    fewest = min(machine["fewest_round_trips"] for machine in machines)
    s_core = {entry["release"]: entry["s_core"] for entry in page["history"]}
    facts = {
        "Releases": "; ".join(f"{release}{f' (S-CORE {s_core[release]})' if s_core[release] else ''} "
                              f"with score_baselibs {page['baselibs'][release]}" for release in page["all_releases"]),
        "Benchmark": f"commit `{context['commit']}`",
        "Machines": f"{len(machines)} of GitHub's ARM64 machines: {context['num_cpus']} CPUs, {context['cpu_model']}",
        "Kernel": f"{', '.join(kernels)}, isolated CPUs: {context['cpus_isolated']}",
        "Compiler": f"{context['compiler']}, `-c opt`",
        "Scheduler": "; ".join(f"{ab.CONFIGURATIONS[configuration]}: {scheduler}"
                               for configuration, scheduler in machines[0]["scheduler"].items()),
        "Method": f"`tools/measure.sh`: {page['rounds']} rounds, at least {fewest:,} round trips for every value",
        **({"Run": f"[measure, {run_url.rstrip('/').rsplit('/', 1)[-1]}]({run_url})"} if run_url else {}),
        "Raw data": ", ".join(f"[machine {number}](../site/data/raw/{run}/machine-{number})"
                              for number in range(1, len(machines) + 1)),
    }
    lines = [f"## {page['date']}, {len(machines)} × {context['cpu_model']}: {subject(page)}", "",
             "| | |", "|---|---|", *(f"| {name} | {value} |" for name, value in facts.items()), "",
             every_release(page) + "What the newest release has changed, all machines together:", "",
             newest_change(page), "The median of the times of all machines, and the range of their changes:", "",
             results_page.summary(page), "",
             f"Each machine on its own, with the change against {first} and its 95 % confidence interval. In the last",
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


# --- files ------------------------------------------------------------------------------------------


def copy_results(measured: Path) -> Path:
    """Copies what can be published to a new folder in site/data/raw/ and returns that folder.

    A machine is missing there if it had another processor or if something failed on it. The others get new numbers.
    """
    folders = sorted((path.parent for path in measured.glob("machine-*/publish/releases.json")),
                     key=lambda folder: int(folder.parent.name.removeprefix("machine-")))
    if len(folders) < results_page.FEWEST_MACHINES:
        raise SystemExit(f"{measured} has results of {len(folders)} machines, but {results_page.FEWEST_MACHINES} are "
                         "needed. Perhaps too many of them had another processor. Then start the workflow again.")
    _, results = results_page.load_releases(folders[0] / "releases.json")
    date = results[0]["context"]["date"][:10]
    names = [date, *(f"{date}-{number}" for number in range(2, 100))]  # a day can have several runs
    run = next(path for path in (results_page.DATA / "raw" / name for name in names) if not path.exists())
    for number, folder in enumerate(folders, start=1):
        shutil.copytree(folder, run / f"machine-{number}")
    return run


def add_to_log(entry: str) -> None:
    """Puts the entry above the ones that are there: the newest run comes first."""
    text = LOG.read_text(encoding="utf-8")
    start = re.search(r"^## \d{4}-\d{2}-\d{2}", text, re.MULTILINE).start()
    LOG.write_text(f"{text[:start]}{entry}\n{text[start:]}", encoding="utf-8")


def publish(measured: Path, run_url: str | None) -> str:
    """Adds the run. Returns the text for the pull request."""
    run = copy_results(measured)
    try:
        page = results_page.calculate(results_page.DATA / "raw")
    except SystemExit:
        shutil.rmtree(run)  # nothing should be left of results that do not belong together
        raise
    results_page.write(page)
    add_to_log(log_entry(page, run.name, run_url))
    return pull_request(page, run_url)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("folder", type=Path, nargs="?", help="the results of all machines")
    what.add_argument("--notes", metavar="RUN", help="only print the text for a GitHub release")
    parser.add_argument("--run-url", metavar="URL", help="the address of the workflow run that has measured this")
    args = parser.parse_args()
    if args.notes:
        # The text needs only what was known at the time of this run, so the later ones are left out.
        page = results_page.calculate(results_page.DATA / "raw", last=args.notes)
        print(notes(page, args.notes))
    else:
        print(publish(args.folder, args.run_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
