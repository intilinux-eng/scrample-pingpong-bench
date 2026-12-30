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
"""Tests for tools/summarise_results.py. Run them with: python3 -m unittest discover -s tools"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import summarise_results as tool


def repetition(index: int, rtt_max: float = 40_000.0, **more) -> dict:
    """One repetition of a test, as Google Benchmark writes it into the result file. The values rise with the index, so
    that a test can tell which repetition a number came from."""
    return {
        "name": "BM_Test/bytes:64", "run_name": "BM_Test/bytes:64/manual_time", "run_type": "iteration",
        "repetitions": 5, "repetition_index": index, "iterations": 20_000, "real_time": 10.0 + index,
        "time_unit": "us", "payload_bytes": 64.0, "samples": 20_000.0, "label": "cpus 2 > 3 > 2",
        "rtt_min_ns": 9000.0 - index, "rtt_p50_ns": 10_000.0 + index, "rtt_p99_ns": 20_000.0 + index,
        "rtt_max_ns": rtt_max, "ping_cross_cpu_pct": 100.0, "pong_cross_cpu_pct": 100.0, **more,
    }


def result_file(*entries: dict, **context) -> dict:
    """A whole result file. The context has things in it that must not be published."""
    return {
        "context": {"date": "2026-12-30T10:00:00+01:00", "host_name": "my-machine", "executable": "/home/me/bench",
                    "topology": "two processes", "reception": "handler",
                    "transport": "score::mw::com (LoLa shared memory)", "score_communication": "0.7.0", **context},
        "benchmarks": list(entries),
    }


def rows_of(*entries: dict) -> list[dict]:
    return tool.summarise(result_file(*entries), "test")["BM_Test"]["rows"]


class CombiningRepetitions(unittest.TestCase):
    def setUp(self):
        maxima = (40_000.0, 1_400_000.0, 41_000.0, 42_000.0, 43_000.0)
        self.row = rows_of(*(repetition(index, value) for index, value in enumerate(maxima)))[0]

    def test_max_is_the_worst_of_all_repetitions(self):
        self.assertEqual(self.row["rtt_max_ns"], 1_400_000.0)

    def test_min_is_the_best_of_all_repetitions(self):
        self.assertEqual(self.row["rtt_min_ns"], 8996.0)

    def test_everything_else_is_the_median(self):
        self.assertEqual(self.row["rtt_p50_ns"], 10_002.0)
        self.assertEqual(self.row["rtt_us"], 12.0)

    def test_counts_and_cpus(self):
        self.assertEqual((self.row["samples"], self.row["repetitions"]), (20_000, 5))
        self.assertEqual(self.row["cpus"], "cpus 2 > 3 > 2")

    def test_a_percentile_that_one_repetition_lacks_is_left_out(self):
        incomplete = repetition(1)
        del incomplete["rtt_p99_ns"]
        for entries in ((repetition(0), incomplete), (incomplete, repetition(0))):
            self.assertNotIn("rtt_p99_ns", rows_of(*entries)[0])
            self.assertIn("rtt_p50_ns", rows_of(*entries)[0])


class UnusableFiles(unittest.TestCase):
    """Files from which no honest table can be made."""

    def test_a_failed_test(self):
        with self.assertRaisesRegex(SystemExit, "timed out"):
            rows_of(repetition(0, error_occurred=True, error_message="timed out"))

    def test_aggregates_without_the_repetitions(self):
        # The median of five maxima is not the maximum, and "iterations" is then the number of repetitions.
        with self.assertRaisesRegex(SystemExit, "aggregates_only"):
            rows_of(repetition(0, run_type="aggregate", aggregate_name="median"))

    def test_warns_when_all_threads_shared_one_cpu(self):
        raw = result_file(repetition(0, ping_cross_cpu_pct=0.0, pong_cross_cpu_pct=0.0))
        with contextlib.redirect_stderr(io.StringIO()) as messages:
            tool.check(raw["context"], tool.summarise(raw, "test"), "test")
        self.assertIn("shared one CPU", messages.getvalue())


class CommandLine(unittest.TestCase):
    def test_prints_tables_and_publishes_without_private_context(self):
        with tempfile.TemporaryDirectory() as folder:
            source, published = Path(folder) / "split.json", Path(folder) / "publish"
            entries = [repetition(index) for index in range(3)]
            source.write_text(json.dumps(result_file(*entries)), encoding="utf-8")
            arguments = ["summarise_results.py", "--publish", str(published), str(source)]
            with mock.patch("sys.argv", arguments), contextlib.redirect_stderr(io.StringIO()), \
                    contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(tool.main(), 0)

            self.assertIn("### Two processes, sleeping: score::mw::com", printed.getvalue())
            self.assertIn("| 64 B | 11.00 | 10.00 | 20.00 | – | 40.00 |", printed.getvalue())
            copy = (published / "split.json").read_text(encoding="utf-8")
            self.assertNotIn("my-machine", copy)
            self.assertNotIn("/home/me", copy)
            self.assertEqual(json.loads(copy)["benchmarks"], entries)


if __name__ == "__main__":
    unittest.main()
