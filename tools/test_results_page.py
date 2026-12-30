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

CONTEXT = {"date": "2026-12-30T10:00:00+00:00", "cpu_model": "Test CPU", "kernel": "7.0.0", "commit": "abc1234",
           "topology": "two processes", "reception": "handler", "transport": "test", "scheduler": "SCHED_OTHER",
           "host_name": "my-laptop"}


def row(test: str, size: int, p50: float, samples: int = 50_000) -> dict:
    """One line of a Google Benchmark result file. The p99 is always twice the median."""
    return {"run_name": f"{test}/bytes:{size}/x", "name": "x", "run_type": "iteration", "real_time": p50 / 1000,
            "time_unit": "us", "payload_bytes": size, "samples": samples, "rtt_p50_ns": p50, "rtt_p99_ns": 2 * p50}


def write_machine(folder: Path, new_release: float, rounds: int = 6) -> None:
    """The raw files of one machine. The old release takes 2 µs, the new one `new_release` times as long."""
    folder.mkdir(parents=True)
    results = [{"configuration": "split-polling", "release": release, "round": index, "context": CONTEXT,
                # Every round is a little slower than the one before, for both releases alike.
                "benchmarks": [row("BM_PingPong_NoFill", size, 2000.0 * factor * (1 + index / 100))
                               for size in (64, 512)]}
               for index in range(1, rounds + 1) for release, factor in (("old", 1.0), ("new", new_release))]
    (folder / "releases.json").write_text(json.dumps({"releases": ["old", "new"], "results": results}),
                                          encoding="utf-8")
    (folder / "baseline.json").write_text(json.dumps({
        "context": {**CONTEXT, "reception": "polling"},
        "benchmarks": [row("BM_Baseline_Spin", 0, 300.0)]}), encoding="utf-8")
    # 640 round trips are enough for a median, but not for a p99.
    copying = [row("BM_PingPong_FullEcho", 64, 3000.0), row("BM_PingPong_FullEcho", 512, 900_000.0, samples=640)]
    (folder / "tests.json").write_text(json.dumps({"context": CONTEXT, "benchmarks": copying}), encoding="utf-8")


class ResultsPage(unittest.TestCase):
    """The data file of the page, made from the raw files of two machines."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name) / "data"

    def make_page(self, *machines: Path) -> tuple[dict, str]:
        """Runs the tool. Returns the content of the data file and what was printed."""
        out = self.data / "page.json"
        arguments = ["results_page.py", *map(str, machines), "--out", str(out)]
        with mock.patch("sys.argv", arguments), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            results_page.main()
        return json.loads(out.read_text(encoding="utf-8")), printed.getvalue()

    def test_every_number_comes_from_the_raw_files(self):
        first, second = self.data / "raw" / "machine-1", self.data / "raw" / "machine-2"
        write_machine(first, 0.5)
        write_machine(second, 0.6)
        page, printed = self.make_page(first, second)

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
        self.assertEqual(page["machines"][1]["releases"]["split-polling"]["new"]["p50_change"][0], -0.4)

        self.assertIn("**two processes, polling**", printed)
        self.assertIn("| 2, Test CPU | 2.07 µs | 1.24 µs, -40.0 % (-40.0 … -40.0) |", printed)
        # Both machines in one line: what is the same, and the range of what is not.
        self.assertIn("| two processes, polling | 2.07 µs | 1.03 … 1.24 µs | -50 … -40 % | 0.30 µs |", printed)

    def test_the_machine_is_described_without_private_context(self):
        machine = self.data / "raw" / "machine-1"
        write_machine(machine, 0.5)
        page, _ = self.make_page(machine)
        self.assertEqual(page["machines"][0]["context"],
                         {"cpu_model": "Test CPU", "kernel": "7.0.0", "commit": "abc1234"})
        self.assertEqual(page["machines"][0]["scheduler"], {"split-polling": "SCHED_OTHER"})

    def test_other_tests_and_missing_percentiles(self):
        machine = self.data / "raw" / "machine-1"
        write_machine(machine, 0.5)
        page, _ = self.make_page(machine)
        copying = page["machines"][0]["tests"]["two processes"]["BM_PingPong_FullEcho"]
        self.assertEqual(copying, {"p50": [3.0, 900.0], "p99": [6.0, None]})

    def test_links_to_the_raw_files_work_from_the_page(self):
        machine = self.data / "raw" / "machine-1"
        write_machine(machine, 0.5)
        page, _ = self.make_page(machine)
        raw = page["machines"][0]["raw"]
        self.assertEqual(raw, [f"raw/machine-1/{name}.json" for name in ("releases", "baseline", "tests")])
        self.assertTrue(all((self.data / path).is_file() for path in raw))

    def test_the_script_has_the_same_data(self):
        machine = self.data / "raw" / "machine-1"
        write_machine(machine, 0.5)
        page, _ = self.make_page(machine)
        script = (self.data / "page.js").read_text(encoding="utf-8")
        self.assertEqual(json.loads(script.removeprefix("window.ARM64_RESULTS = ").rstrip(";\n")), page)

    def test_too_few_rounds_are_refused(self):
        machine = self.data / "raw" / "machine-1"
        write_machine(machine, 0.5, rounds=2)
        with self.assertRaisesRegex(SystemExit, "too few rounds"):
            self.make_page(machine)


if __name__ == "__main__":
    unittest.main()
