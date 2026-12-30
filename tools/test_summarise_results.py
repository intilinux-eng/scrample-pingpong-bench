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
"""Tests for summarise_results.py. Run all tool tests with: python3 -m unittest discover -s tools"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import summarise_results as tool


# One repetition of a benchmark, as Google Benchmark writes it into the result file. The values rise with the index, so
# that a test can tell which repetition a number came from.
def repetition(index: int, rtt_max: float, samples: int = 20_000, size: int = 64, **more) -> dict:
    return {
        "name": f"BM_Test/bytes:{size}", "run_name": f"BM_Test/bytes:{size}/manual_time", "run_type": "iteration",
        "repetitions": 5, "repetition_index": index, "iterations": samples, "real_time": 10.0 + index,
        "time_unit": "us", "payload_bytes": float(size), "samples": float(samples), "label": "cpus 2 > 3 > 2",
        "rtt_min_ns": 9000.0 - index, "rtt_p50_ns": 10_000.0 + index, "rtt_p99_ns": 20_000.0 + index,
        "rtt_p999_ns": 30_000.0 + index, "rtt_max_ns": rtt_max, "ping_cross_cpu_pct": 100.0,
        "pong_cross_cpu_pct": 100.0, **more,
    }


# A whole result file. The context has things in it that must not be published.
def result_file(*entries: dict) -> dict:
    return {
        "context": {"date": "2026-12-30T10:00:00+01:00", "host_name": "my-laptop",
                    "executable": "/home/me/bench", "topology": "two processes",
                    "transport": "score::mw::com (LoLa shared memory)", "score_communication": "0.7.0"},
        "benchmarks": list(entries),
    }


class CombiningRepetitions(unittest.TestCase):
    def setUp(self):
        maxima = (40_000.0, 1_400_000.0, 41_000.0, 42_000.0, 43_000.0)
        raw = result_file(*(repetition(index, value) for index, value in enumerate(maxima)))
        self.row = tool.summarise(raw, "test")["BM_Test"]["rows"][0]

    def test_max_is_the_worst_of_all_repetitions(self):
        self.assertEqual(self.row["rtt_max_ns"], 1_400_000.0)

    def test_min_is_the_best_of_all_repetitions(self):
        self.assertEqual(self.row["rtt_min_ns"], 8996.0)

    def test_everything_else_is_the_median(self):
        self.assertEqual(self.row["rtt_p50_ns"], 10_002.0)
        self.assertEqual(self.row["rtt_us"], 12.0)

    def test_counts(self):
        self.assertEqual((self.row["samples"], self.row["repetitions"]), (20_000, 5))
        self.assertEqual(self.row["cpus"], "cpus 2 > 3 > 2")


class UnsupportedPercentiles(unittest.TestCase):
    def row(self, samples: int) -> dict:
        return tool.summarise(result_file(repetition(0, 1.0, samples)), "test")["BM_Test"]["rows"][0]

    def test_p999_needs_ten_thousand_samples(self):
        self.assertIn("rtt_p999_ns", self.row(10_000))
        self.assertNotIn("rtt_p999_ns", self.row(9_999))

    def test_p99_needs_a_thousand_samples(self):
        self.assertIn("rtt_p99_ns", self.row(1_000))
        self.assertNotIn("rtt_p99_ns", self.row(642))
        self.assertIn("rtt_p50_ns", self.row(642))


def old_repetition(**more) -> dict:
    return {
        "name": "BM_Test/bytes:4096", "run_name": "BM_Test/bytes:4096", "run_type": "iteration", "repetitions": 5,
        "iterations": 100_531, "real_time": 6.6, "time_unit": "us", "payload_bytes": 4096.0,
        "oneway_min_ns": 3000.0, "oneway_mean_ns": 3300.0, "oneway_p50_ns": 3230.0, "oneway_p99_ns": 4513.0,
        "oneway_p999_ns": 6922.0, "oneway_max_ns": 151_303.0, "jitter_stddev_ns": 553.0,
        "jitter_peak_to_peak_ns": 148_303.0, "wall_round_trips_per_sec": 1.0, **more,
    }


class OldResultFiles(unittest.TestCase):
    """Files written before December 2026 have one-way values (RTT / 2) and no sample count."""

    def test_one_way_values_become_round_trips(self):
        row = tool.summarise(result_file(old_repetition()), "old")["BM_Test"]["rows"][0]
        self.assertEqual(row["rtt_p50_ns"], 6460.0)
        self.assertEqual(row["rtt_max_ns"], 302_606.0)
        self.assertEqual(row["rtt_stddev_ns"], 1106.0)
        self.assertEqual(row["samples"], 100_531)
        self.assertFalse([key for key in row if key.startswith(("oneway", "jitter"))])

    def test_aggregates_do_not_claim_a_worst_case_or_five_samples(self):
        # In an aggregate row "iterations" is the number of repetitions. It used to be published as the
        # number of round trips.
        entry = old_repetition(run_type="aggregate", aggregate_name="median", iterations=5)
        with contextlib.redirect_stderr(io.StringIO()) as messages:
            row = tool.summarise(result_file(entry), "old")["BM_Test"]["rows"][0]
        self.assertIn("aggregates only", messages.getvalue())
        self.assertNotIn("rtt_max_ns", row)
        self.assertEqual(row["samples"], 75_757)  # 0.5 s of measuring time at 6.6 µs each
        self.assertTrue(row["samples_estimated"])
        self.assertEqual(row["repetitions"], 5)
        self.assertEqual(row["rtt_p999_ns"], 13_844.0)


class CommandLine(unittest.TestCase):
    def test_publishes_raw_data_without_private_context(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "split.json"
            entries = [repetition(index, 1.0) for index in range(3)]
            source.write_text(json.dumps(result_file(*entries)), encoding="utf-8")
            out = Path(folder) / "site" / "results.json"
            arguments = ["summarise_results.py", "--label", "two processes", str(source), "--out", str(out)]
            with mock.patch("sys.argv", arguments), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(tool.main(), 0)

            run = json.loads(out.read_text(encoding="utf-8"))["runs"][0]
            self.assertEqual(run["raw"], ["raw/2026-12-30_split.json"])
            text = (out.parent / run["raw"][0]).read_text(encoding="utf-8")
            self.assertNotIn("my-laptop", text)
            self.assertNotIn("/home/me", text)
            self.assertEqual(json.loads(text)["benchmarks"], entries)
            self.assertNotIn("host_name", run["context"])

    def test_warns_when_all_threads_shared_one_cpu(self):
        entry = repetition(0, 1.0, ping_cross_cpu_pct=0.0, pong_cross_cpu_pct=0.0)
        raw = result_file(entry)
        with contextlib.redirect_stderr(io.StringIO()) as messages:
            tool.check_context(raw["context"], tool.summarise(raw, "test"), "test")
        self.assertIn("shared one CPU", messages.getvalue())


if __name__ == "__main__":
    unittest.main()
