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
"""Tests for tools/results_page.py and tools/publish_run.py. Run them with: python3 -m unittest discover -s tools"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ab
import publish_run
import results_page

CONTEXT = {"date": "2026-12-30T10:00:00+00:00", "cpu_model": "Test CPU", "num_cpus": 4, "kernel": "7.0.0-1-test",
           "compiler": "GCC 13.3.0", "cpus_isolated": "none", "commit": "abc1234", "transport": "test",
           "scheduler": "SCHED_OTHER", "score_baselibs": "0.3.0"}

# What every configuration takes in ns, with the first release and without mw::com.
CONFIGURATIONS = {"single-handler": (18_000.0, 14_000.0), "split-handler": (24_000.0, 18_000.0),
                  "split-polling": (2000.0, 300.0)}


def row(test: str, size: int, p50: float) -> dict:
    """One line of a result file. The p99 is always twice the median."""
    return {"run_name": f"{test}/bytes:{size}/x", "name": "x", "run_type": "iteration", "real_time": p50 / 1000,
            "time_unit": "us", "payload_bytes": size, "samples": 50_000, "rtt_p50_ns": p50, "rtt_p99_ns": 2 * p50}


def write_machine(folder: Path, newest: float, releases: tuple[str, ...] = ("0.1.1", "0.7.0"), rounds: int = 6,
                  **context) -> Path:
    """The files that tools/measure.sh publishes on one machine. The newest release needs `newest` times as long as the
    first one, and a release between them 0.6 times as long."""
    folder.mkdir(parents=True)
    factors = {release: 0.6 for release in releases} | {releases[0]: 1.0, releases[-1]: newest}
    results = [{"configuration": configuration, "release": release, "round": index,
                "context": {**CONTEXT, "score_communication": release, **context},
                # Every round is a little slower than the one before, for all releases alike.
                "benchmarks": [row("BM_PingPong_NoFill", size, time * factors[release] * (1 + index / 100))
                               for size in (64, 512)]}
               for configuration, (time, _) in CONFIGURATIONS.items()
               for index in range(1, rounds + 1) for release in releases]
    (folder / "releases.json").write_text(json.dumps({"releases": releases, "results": results}), encoding="utf-8")
    large = row("BM_PingPong_FullEcho", 512, 900_000.0)
    del large["rtt_p99_ns"]  # too few round trips for it
    for configuration, (_, without) in CONFIGURATIONS.items():
        topology, reception = configuration.split("-")
        context = {**CONTEXT, "topology": {"single": "one process", "split": "two processes"}[topology],
                   "reception": reception}
        tests = {"baseline": [row("BM_Baseline_Spin", 0, without)] if reception == "polling" else
                             [row("BM_Baseline_Futex", 0, 14_000.0), row("BM_Baseline_UnixSocket", 0, without)],
                 "mwcom": [row("BM_PingPong_FullEcho", 64, 25_000.0), large]}
        for tool, rows in tests.items():
            (folder / f"{tool}_{topology}_{reception}.json").write_text(
                json.dumps({"context": context, "benchmarks": rows}), encoding="utf-8")
    return folder


class PublishedFiles(unittest.TestCase):
    """A folder with everything that the tools write to, and three machines that have measured something."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "data"
        (self.data / "raw").mkdir(parents=True)
        self.readme, self.log = self.root / "README.md", self.root / "results-log.md"
        self.readme.write_text("Results: <!--=results-->old<!--/--> Saved <!--=saved--><!--/-->.\n", encoding="utf-8")
        self.log.write_text("# Results log\n\nAbout it.\n\n## 2026-01-01, the run before\n", encoding="utf-8")
        releases = [ab.Release("0.1.1", "abc1234", "v0.5.0-alpha"), ab.Release("0.7.0", ".")]
        for target, name, value in ((results_page, "DATA", self.data), (results_page, "README", self.readme),
                                    (publish_run, "LOG", self.log), (ab, "read_versions", lambda: releases)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def write_run(self, name: str, *newest: float, **more) -> Path:
        """A published run with one machine for each number."""
        run = self.data / "raw" / name
        for number, factor in enumerate(newest, start=1):
            write_machine(run / f"machine-{number}", factor, **more)
        return run

    def write_measured(self, *newest: float, **more) -> Path:
        """What the workflow has downloaded: like a published run, but one level deeper and with gaps in the numbers."""
        measured = Path(tempfile.mkdtemp(dir=self.root))
        for number, factor in enumerate(newest, start=1):
            write_machine(measured / f"machine-{5 * number}" / "publish", factor, **more)
        return measured


class ResultsPage(PublishedFiles):
    """The data file of the page. In the usual run the new release takes 50, 60 and 90 % of the time of the old one."""

    def make_page(self, *newest: float, **more) -> dict:
        self.write_run("2026-12-30", *(newest or (0.5, 0.6, 0.9)), **more)
        return results_page.calculate(self.data / "raw")

    def test_one_machine(self):
        page = self.make_page()
        self.assertEqual((page["date"], page["releases"], page["rounds"]), ("2026-12-30", ["0.1.1", "0.7.0"], 6))
        self.assertEqual([size["label"] for size in page["sizes"]], ["64 B", "512 B"])

        # The median of the rounds 1.01, 1.02, ... 1.06 is 1.035 times the base value.
        old, new = (page["machines"][0]["releases"]["split-polling"][name] for name in ("0.1.1", "0.7.0"))
        self.assertEqual((old["p50"], old["p99"], old["p50_all"]), ([2.07, 2.07], [4.14, 4.14], 2.07))
        self.assertEqual(new["p50"], [1.035, 1.035])
        # The slowdown over the rounds hits both releases, so the change is exact and has no uncertainty.
        self.assertEqual(new["p50_change"], [-0.5, -0.5, -0.5])
        self.assertEqual(new["p50_step"], [-0.5, -0.5, -0.5])  # there are only two releases, so it is the same
        self.assertNotIn("p50_change", old)

    def test_all_machines(self):
        page = self.make_page()
        new = page["all_machines"]["releases"]["split-polling"]["0.7.0"]
        self.assertEqual((new["p50"], new["p50_all"]), ([1.242, 1.242], 1.242))  # the median, from machine 2
        mean, low, high = new["p50_change"]
        self.assertAlmostEqual(mean, (0.5 * 0.6 * 0.9) ** (1 / 3) - 1, places=4)
        self.assertTrue(low < -0.5 and high > -0.1)  # three machines that disagree show little

    def test_other_tests_and_missing_percentiles(self):
        page = self.make_page()
        for source in (page["machines"][0], page["all_machines"]):
            copying = source["tests"]["two processes, polling"]["BM_PingPong_FullEcho"]
            self.assertEqual(copying, {"p50": [25.0, 900.0], "p99": [50.0, None]})

    def test_links_to_the_raw_files_work_from_the_page(self):
        raw = self.make_page()["machines"][0]["raw"]
        self.assertEqual(raw[0], "raw/2026-12-30/machine-1/releases.json")
        self.assertEqual(len(raw), 7)
        self.assertTrue(all((self.data / path).is_file() for path in raw))

    def test_releases_get_the_name_of_their_version(self):
        # The first published run called them v0.5.0-alpha and so on, after the S-CORE releases.
        run = self.write_run("2026-12-30", 0.5, 0.6, 0.9)
        for path in run.glob("*/releases.json"):
            path.write_text(path.read_text(encoding="utf-8").replace('"releases": ["0.1.1", "0.7.0"]',
                                                                     '"releases": ["v0.5.0-alpha", "v1.0.0"]')
                            .replace('"release": "0.1.1"', '"release": "v0.5.0-alpha"')
                            .replace('"release": "0.7.0"', '"release": "v1.0.0"'), encoding="utf-8")
        self.assertEqual(results_page.calculate(self.data / "raw")["releases"], ["0.1.1", "0.7.0"])

    def test_different_machines_are_refused(self):
        run = self.write_run("2026-12-30", 0.5, 0.5)
        write_machine(run / "machine-3", 0.5, cpu_model="Other CPU")
        with self.assertRaisesRegex(SystemExit, "cpu_model differs: Other CPU, Test CPU"):
            results_page.calculate(self.data / "raw")

    def test_too_few_machines_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "2 machines are not enough"):
            self.make_page(0.5, 0.5)

    def test_too_few_rounds_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "too few rounds"):
            self.make_page(0.5, 0.5, 0.5, rounds=2)


class History(PublishedFiles):
    """All releases that were ever measured, over several runs."""

    def test_machines_of_different_runs_are_counted_together(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        self.write_run("2027-01-04", 0.5, 0.5, 0.5, releases=("0.1.1", "0.7.0", "0.10.0"), date="2027-01-04T10:00:00")
        page = results_page.calculate(self.data / "raw")
        self.assertEqual((page["date"], page["releases"]), ("2027-01-04", ["0.1.1", "0.7.0", "0.10.0"]))
        first, before, newest = page["history"]
        self.assertEqual([entry["release"] for entry in page["history"]], ["0.1.1", "0.7.0", "0.10.0"])
        self.assertEqual((first["s_core"], first["change"]), ("v0.5.0-alpha", {}))
        self.assertEqual((before["measured"], before["machines"]), ("2026-12-30", 6))  # in both runs
        self.assertEqual((newest["measured"], newest["machines"]), ("2027-01-04", 3))
        self.assertEqual(before["change"]["split-polling"], [-0.4, -0.4, -0.4])
        self.assertEqual(newest["change"]["split-polling"], [-0.5, -0.5, -0.5])
        # The same as it was before the second run.
        self.assertEqual(results_page.calculate(self.data / "raw", last="2026-12-30")["releases"], ["0.1.1", "0.7.0"])

    def test_a_step_counts_only_machines_with_both_releases(self):
        # The first run has skipped 0.6.0, so it does not know what 0.7.0 has changed. The second one does.
        self.write_run("2026-12-30", 0.5, 0.5, 0.5)
        self.write_run("2027-01-04", 0.3, 0.3, 0.3, releases=("0.1.1", "0.6.0", "0.7.0"))
        first, middle, newest = results_page.calculate(self.data / "raw")["history"]
        self.assertEqual((first["step"], middle["machines"], newest["machines"]), ({}, 3, 6))
        self.assertEqual(middle["step"]["split-polling"], [-0.4, -0.4, -0.4])
        self.assertEqual(newest["step"]["split-polling"], [-0.5, -0.5, -0.5])  # from 0.6 to 0.3, in the second run only
        self.assertGreater(newest["change"]["split-polling"][0], -0.7)  # 0.5 and 0.3, from both runs

    def test_a_step_is_missing_if_no_run_has_both_releases(self):
        self.write_run("2026-12-30", 0.5, 0.5, 0.5, releases=("0.1.1", "0.7.0"))
        self.write_run("2027-01-04", 0.6, 0.6, 0.6, releases=("0.1.1", "0.6.0"))
        history = results_page.calculate(self.data / "raw")["history"]
        self.assertEqual([list(entry["step"]) for entry in history], [[], list(CONFIGURATIONS), []])

    def test_a_run_with_all_releases_shows_three_in_the_tables(self):
        self.write_run("2026-12-30", 0.5, 0.5, 0.5, releases=("0.1.1", "0.2.0", "0.6.0", "0.7.0", "0.10.0"))
        page = results_page.calculate(self.data / "raw")
        self.assertEqual(page["releases"], ["0.1.1", "0.7.0", "0.10.0"])
        self.assertEqual(list(page["machines"][0]["releases"]["split-polling"]), ["0.1.1", "0.7.0", "0.10.0"])
        self.assertEqual([entry["release"] for entry in page["history"]],
                         ["0.1.1", "0.2.0", "0.6.0", "0.7.0", "0.10.0"])
        self.assertEqual([entry["step"].get("split-polling", [None])[0] for entry in page["history"]],
                         [None, -0.4, 0.0, 0.0, -0.166667])
        self.assertNotIn("changes", results_page.page_data(page)["machines"][0])

    def test_a_run_without_the_first_release_is_refused(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        self.write_run("2027-01-04", 0.5, 0.5, 0.5, releases=("0.7.0", "0.8.0"))
        with self.assertRaisesRegex(SystemExit, "compares with 0.7.0 and not with 0.1.1"):
            results_page.calculate(self.data / "raw")


class SingleChanges(PublishedFiles):
    """Changes of mw::com that were measured on their own."""

    def test_a_change_is_compared_with_the_state_right_before_it(self):
        self.write_run("2026-12-30", 0.5, 0.5, 0.5)
        folder = self.data / "changes" / "218-and-268"
        folder.mkdir(parents=True)
        for number in (1, 2, 3):
            # From one state to the next: 1.0, 0.6, 0.6 and 0.3 times the time.
            machine = write_machine(self.root / f"measured-{number}", 0.3,
                                    releases=("406aaef0", "8aa05cde", "0.2.1", "ec30cd28"))
            (machine / "releases.json").rename(folder / f"machine-{number}.json")
        page = results_page.calculate(self.data / "raw")
        first, second = page["changes"]  # there are no results for the third one here
        self.assertEqual((first["name"], first["release"], first["machines"]), ("#218", "0.2.0", 3))
        self.assertEqual(first["change"]["split-polling"], [-0.4, -0.4, -0.4])
        self.assertEqual((second["name"], second["change"]["split-handler"]), ("#268", [-0.5, -0.5, -0.5]))
        # They are not releases, so they are not in the chart with all releases.
        self.assertEqual([entry["release"] for entry in page["history"]], ["0.1.1", "0.7.0"])
        # Two changes that together are 0.3 times the time, but the newest release needs 0.5 times the time.
        self.assertAlmostEqual(results_page.share_of_changes(page), 1.74, places=2)


class Text(PublishedFiles):
    """The numbers in the text, and whether the text still fits them."""

    def test_values(self):
        self.write_run("2026-12-30", 0.5, 0.6, 0.9)
        text = results_page.calculate(self.data / "raw")["text"]
        self.assertEqual((text["first"], text["before"], text["newest"]), ("0.1.1", "0.1.1", "0.7.0"))
        self.assertEqual((text["date"], text["machines"], text["kernel"], text["compiler"], text["trips"]),
                         ("30 December 2026", "three", "7.0", "GCC 13.3", "50\u00a0000"))
        self.assertEqual((text["polling"], text["socket"], text["copying"]),
                         ("1.24\u00a0µs", "18.0\u00a0µs", "900\u00a0µs"))
        self.assertEqual(text["s-core"], "S-CORE v0.5.0-alpha contains 0.1.1, and 0.7.0 is newer")
        # The median of the times, the range of the changes.
        self.assertIn("| Two processes, polling | 2.07 µs | 1.24 µs | −50.0 … −10.0 % | 0.30 µs |", text["results"])

    def test_the_newest_step_in_words(self):
        self.assertEqual(results_page.step_in_words([-0.02, -0.03, -0.01]), "2.0 % faster")
        self.assertEqual(results_page.step_in_words([0.051, 0.03, 0.07]), "5.1 % slower")
        self.assertEqual(results_page.step_in_words([-0.02, -0.05, 0.01]), "no difference shown")

        def sentence(single: float, split: float, polling: float) -> str:
            steps = zip(CONFIGURATIONS, (single, split, polling), strict=True)
            history = [{"step": {}}, {"step": {name: [step, step - 0.01, step + 0.01] for name, step in steps}}]
            return results_page.newest_step({"history": history})

        self.assertEqual(sentence(-0.02, 0.0, 0.0), "2.0 % faster in one process that sleeps, no difference shown "
                                                    "in two processes that sleep and in two processes that poll")
        self.assertEqual(sentence(0.0, 0.0, 0.0), "no difference shown, neither when sleeping nor when polling")

    def test_a_claim_that_is_not_true_any_more_is_found(self):
        self.write_run("2026-12-30", 0.9, 0.9, 0.9)
        page = results_page.calculate(self.data / "raw")
        gained = "In microseconds, sleeping and polling have gained about the same."
        self.assertEqual(results_page.unsupported_statements(page), [gained])  # 10 % each, so it is false here
        self.write_run("2027-01-04", 1.1, 1.1, 1.1)
        slower = results_page.unsupported_statements(results_page.calculate(self.data / "raw"))
        self.assertEqual(slower, ["The releases got faster since the first one.", gained])

    def test_fill_in(self):
        text = "Now <!--=time-->5 µs<!--/--> and <!--=time--><!--/-->."
        self.assertEqual(results_page.fill_in(text, {"time": "7\u00a0µs"}),
                         "Now <!--=time-->7 µs<!--/--> and <!--=time-->7 µs<!--/-->.")
        with self.assertRaisesRegex(SystemExit, "'time', which does not exist"):
            results_page.fill_in(text, {})


class PublishRun(PublishedFiles):
    """Everything that happens when a new run comes in."""

    def publish(self, *newest: float, **more) -> str:
        return publish_run.publish(self.write_measured(*newest, **more), "https://example.org/runs/42")

    def test_the_run_is_added_everywhere(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        text = self.publish(0.5, 0.6, 0.55, releases=("0.1.1", "0.7.0", "0.8.0"), date="2027-01-04T10:00:00")

        # The raw files, with the machines numbered from 1.
        run = self.data / "raw" / "2027-01-04"
        self.assertEqual(sorted(path.name for path in run.iterdir()), ["machine-1", "machine-2", "machine-3"])
        # The page, as data and as a script.
        page = json.loads((self.data / "results.json").read_text(encoding="utf-8"))
        script = (self.data / "results.js").read_text(encoding="utf-8")
        self.assertEqual(page["releases"][-1], "0.8.0")
        self.assertEqual(json.loads(script.removeprefix("window.RESULTS = ").rstrip(";\n")), page)
        # The README, only between the marks.
        readme = self.readme.read_text(encoding="utf-8")
        self.assertTrue(readme.startswith("Results: <!--=results-->\n\n| Round trip | 0.1.1 | 0.7.0 | 0.8.0 |"), readme)
        self.assertTrue(readme.endswith(" µs<!--/-->.\n"), readme)
        # The log, with the newest run first.
        log = self.log.read_text(encoding="utf-8")
        self.assertLess(log.index("About it."), log.index("## 2027-01-04, 3 × Test CPU: communication 0.8.0"))
        self.assertLess(log.index("## 2027-01-04"), log.index("## 2026-01-01"))
        self.assertIn("| Run | [measure, 42](https://example.org/runs/42) |", log)
        self.assertIn("| 1 | 2.07 µs | 1.24 µs, −40.0 % (−40.0 … −40.0) | 1.03 µs, −50.0 % (−50.0 … −50.0) |", log)
        self.assertIn("[machine 3](../site/data/raw/2027-01-04/machine-3)", log)
        # The text for the pull request.
        self.assertTrue(text.startswith("Results for communication 0.8.0\n\ncommunication 0.8.0 is out"), text)
        self.assertIn("| Two processes, polling | ≈ −8.6 %", text)
        self.assertIn("does not fit these numbers", text)

    def test_the_same_release_again_on_the_same_day(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        text = self.publish(0.6, 0.6, 0.6)
        self.assertTrue((self.data / "raw" / "2026-12-30-2" / "machine-3" / "releases.json").is_file())
        self.assertTrue(text.startswith("New results of 2026-12-30\n\ncommunication 0.7.0 was measured again."), text)

    def test_the_same_release_again_later(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        text = self.publish(0.6, 0.6, 0.6, date="2027-01-04T10:00:00")
        self.assertTrue(text.startswith("New results of 2027-01-04\n\ncommunication 0.7.0 was measured again."), text)

    def test_a_run_with_all_releases(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        text = self.publish(0.5, 0.5, 0.5, releases=("0.1.1", "0.2.0", "0.6.0", "0.7.0"), date="2027-01-04T10:00:00")
        self.assertTrue(text.startswith("Results for communication 0.1.1 to 0.7.0\n\nOne run with all these"), text)
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("## 2027-01-04, 3 × Test CPU: communication 0.1.1 to 0.7.0\n", log)
        for written in (text, log):
            tables = written.split("All 4 releases of this run")[1]
            against_the_first, against_the_one_before = tables.split("What each release has changed")[:2]
            row = "| 0.6.0 | " + " | ".join(["−40.0 % (−40.0 … −40.0)"] * 3) + " |"
            self.assertIn(row, against_the_first)
            self.assertIn(row.replace("−40.0 % (−40.0 … −40.0)", "≈ 0.0 % (0.0 … 0.0)"), against_the_one_before)

    def test_nothing_is_left_of_a_run_that_cannot_be_published(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        with self.assertRaisesRegex(SystemExit, "results of 2 machines, but 3 are needed"):
            self.publish(0.6, 0.6)
        with self.assertRaisesRegex(SystemExit, "too few rounds"):
            self.publish(0.6, 0.6, 0.6, rounds=2)
        self.assertEqual([path.name for path in (self.data / "raw").iterdir()], ["2026-12-30"])

    def test_notes_for_the_github_release(self):
        self.write_run("2026-12-30", 0.6, 0.6, 0.6)
        with mock.patch("sys.argv", ["publish_run.py", "--notes", "2026-12-30"]), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            publish_run.main()
        self.assertTrue(printed.getvalue().startswith("communication 0.7.0, measured on 30 December 2026\n\n| Round"))
        self.assertIn("`site/data/raw/2026-12-30`", printed.getvalue())


class ThisRepository(unittest.TestCase):
    """The published files themselves."""

    def test_the_page_and_the_readme_have_the_numbers_of_the_raw_files(self):
        page = results_page.calculate(results_page.DATA / "raw")
        advice = "The numbers do not come from the raw files. Run: tools/results_page.py"
        published = json.loads((results_page.DATA / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(published, json.loads(json.dumps(results_page.page_data(page))), advice)
        readme = results_page.README.read_text(encoding="utf-8")
        self.assertEqual(readme, results_page.fill_in(readme, page["text"]), advice)

    def test_the_page_asks_only_for_values_that_exist(self):
        published = json.loads((results_page.DATA / "results.json").read_text(encoding="utf-8"))
        html = (ab.ROOT / "site" / "index.html").read_text(encoding="utf-8")
        for name in html.split('<script src="data/results.js">')[0].split('data-value="')[2:]:
            self.assertIn(name.split('"')[0], published["text"])


if __name__ == "__main__":
    unittest.main()
