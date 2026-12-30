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
"""Tests for tools/results_page.py. Run them with: python3 -m unittest discover -s tools"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import results_page

CONTEXT = {"date": "2026-12-30T10:00:00+00:00", "cpu_model": "Test CPU", "num_cpus": 4, "kernel": "7.0.0",
           "compiler": "GCC 13", "cpus_isolated": "none", "commit": "abc1234", "topology": "two processes",
           "reception": "polling", "transport": "test", "scheduler": "SCHED_OTHER"}


def row(test: str, size: int, p50: float) -> dict:
    """One line of a result file. The p99 is always twice the median."""
    return {"run_name": f"{test}/bytes:{size}/x", "name": "x", "run_type": "iteration", "real_time": p50 / 1000,
            "time_unit": "us", "payload_bytes": size, "samples": 50_000, "rtt_p50_ns": p50, "rtt_p99_ns": 2 * p50}


def write_machine(folder: Path, new_release: float, rounds: int = 6, **context) -> Path:
    """The published files of one machine. The old release takes 2 µs, the new one `new_release` times as long."""
    folder.mkdir(parents=True)
    results = [{"configuration": "split-polling", "release": release, "round": index, "context": {**CONTEXT, **context},
                # Every round is a little slower than the one before, for both releases alike.
                "benchmarks": [row("BM_PingPong_NoFill", size, 2000.0 * factor * (1 + index / 100))
                               for size in (64, 512)]}
               for index in range(1, rounds + 1) for release, factor in (("old", 1.0), ("new", new_release))]
    (folder / "releases.json").write_text(json.dumps({"releases": ["old", "new"], "results": results}),
                                          encoding="utf-8")
    large = row("BM_PingPong_FullEcho", 512, 900_000.0)
    del large["rtt_p99_ns"]  # too few round trips for it
    for name, rows in (("baseline_split_polling", [row("BM_Baseline_Spin", 0, 300.0)]),
                       ("mwcom_split_polling", [row("BM_PingPong_FullEcho", 64, 3000.0), large])):
        (folder / f"{name}.json").write_text(json.dumps({"context": CONTEXT, "benchmarks": rows}), encoding="utf-8")
    return folder


class ResultsPage(unittest.TestCase):
    """The data file of the page, made from the files of three machines."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name) / "data"

    def machine(self, number: int, new_release: float = 0.5, **more) -> Path:
        return write_machine(self.data / "raw" / f"machine-{number}", new_release, **more)

    def make_page(self, *machines: Path) -> tuple[dict, str]:
        """Runs the tool. Returns the content of the data file and what was printed."""
        out = self.data / "results.json"
        arguments = ["results_page.py", *map(str, machines), "--out", str(out)]
        with mock.patch("sys.argv", arguments), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            results_page.main()
        return json.loads(out.read_text(encoding="utf-8")), printed.getvalue()

    def make_usual_page(self) -> tuple[dict, str]:
        """The new release takes 50, 60 and 90 % of the time of the old one."""
        return self.make_page(self.machine(1, 0.5), self.machine(2, 0.6), self.machine(3, 0.9))

    def test_one_machine(self):
        page, _ = self.make_usual_page()
        self.assertEqual((page["date"], page["releases"], page["rounds"]), ("2026-12-30", ["old", "new"], 6))
        self.assertEqual([size["label"] for size in page["sizes"]], ["64 B", "512 B"])

        # The median of the rounds 1.01, 1.02, ... 1.06 is 1.035 times the base value.
        old, new = (page["machines"][0]["releases"]["split-polling"][name] for name in ("old", "new"))
        self.assertEqual((old["p50"], old["p99"], old["p50_all"]), ([2.07, 2.07], [4.14, 4.14], 2.07))
        self.assertEqual(new["p50"], [1.035, 1.035])
        # The slowdown over the rounds hits both releases, so the change is exact and has no uncertainty.
        self.assertEqual(new["p50_change"], [-0.5, -0.5, -0.5])
        self.assertEqual(new["p50_step"], [-0.5, -0.5, -0.5])  # there are only two releases, so it is the same
        self.assertNotIn("p50_change", old)

    def test_all_machines(self):
        page, _ = self.make_usual_page()
        new = page["all_machines"]["releases"]["split-polling"]["new"]
        self.assertEqual((new["p50"], new["p50_all"]), ([1.242, 1.242], 1.242))  # the median, from machine 2
        mean, low, high = new["p50_change"]
        self.assertAlmostEqual(mean, (0.5 * 0.6 * 0.9) ** (1 / 3) - 1, places=4)
        self.assertTrue(low < -0.5 and high > -0.1)  # three machines that disagree show little
        copying = page["all_machines"]["tests"]["two processes, polling"]["BM_PingPong_FullEcho"]
        self.assertEqual(copying, {"p50": [3.0, 900.0], "p99": [6.0, None]})

    def test_the_printed_tables(self):
        _, printed = self.make_usual_page()
        # All machines in one line: the median of the times, the range of the changes.
        self.assertIn("| Two processes, polling | 2.07 µs | 1.24 µs | −50.0 … −10.0 % | 0.30 µs |", printed)
        # Every machine in a line of its own.
        self.assertIn("| 2 | 2.07 µs | 1.24 µs, −40.0 % (−40.0 … −40.0) |", printed)
        self.assertIn("| all | 2.07 µs | 1.24 µs, ≈ −35.4 %", printed)
        self.assertIn("3 × Test CPU", printed)

    def test_other_tests_and_missing_percentiles(self):
        page, _ = self.make_usual_page()
        copying = page["machines"][0]["tests"]["two processes, polling"]["BM_PingPong_FullEcho"]
        self.assertEqual(copying, {"p50": [3.0, 900.0], "p99": [6.0, None]})

    def test_links_to_the_raw_files_work_from_the_page(self):
        page, _ = self.make_usual_page()
        raw = page["machines"][0]["raw"]
        self.assertEqual(raw, [f"raw/machine-1/{name}.json"
                               for name in ("releases", "baseline_split_polling", "mwcom_split_polling")])
        self.assertTrue(all((self.data / path).is_file() for path in raw))

    def test_the_script_has_the_same_data(self):
        page, _ = self.make_usual_page()
        script = (self.data / "results.js").read_text(encoding="utf-8")
        self.assertEqual(json.loads(script.removeprefix("window.RESULTS = ").rstrip(";\n")), page)

    def test_different_machines_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "cpu_model differs: Other CPU, Test CPU"):
            self.make_page(self.machine(1), self.machine(2), self.machine(3, cpu_model="Other CPU"))

    def test_too_few_machines_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "2 machines are not enough"):
            self.make_page(self.machine(1), self.machine(2))

    def test_too_few_rounds_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "too few rounds"):
            self.make_page(self.machine(1, rounds=2), self.machine(2), self.machine(3))


if __name__ == "__main__":
    unittest.main()
