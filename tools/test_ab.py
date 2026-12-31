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
"""Tests for ab.py. Run all tool tests with: python3 -m unittest discover -s tools"""

import argparse
import collections
import contextlib
import io
import itertools
import json
import math
import random
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ab


class Schedule(unittest.TestCase):
    """The order of the releases must not favour one of them."""

    def test_every_release_is_in_every_position_equally_often(self):
        for count in (2, 3, 4):
            labels = list("ABCD"[:count])
            orders = ab.schedule(labels, 2 * count)
            positions = collections.Counter((label, place) for order in orders for place, label in enumerate(order))
            self.assertEqual(set(positions.values()), {2})

    def test_three_releases_take_every_order_once(self):
        orders = {tuple(order) for order in ab.schedule(["A", "B", "C"], 6)}
        self.assertEqual(orders, set(itertools.permutations("ABC")))


class Settle(unittest.TestCase):
    """Waiting for the machine to calm down, with a clock and a load that the test makes up."""

    def test_waits_for_the_load_to_drop_but_not_forever(self):
        clock = itertools.count(step=10)
        loads = iter([(8.0, 0, 0), (2.0, 0, 0), (0.5, 0, 0)])
        with mock.patch.object(ab.os, "getloadavg", lambda: next(loads)), mock.patch.object(ab.time, "sleep"), \
                mock.patch.object(ab.time, "monotonic", lambda: next(clock)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            ab.wait_until_idle(300)
        self.assertEqual(output.getvalue().count("waiting"), 2)

        with mock.patch.object(ab.os, "getloadavg", lambda: (8.0, 0, 0)), \
                contextlib.redirect_stderr(io.StringIO()) as messages:
            ab.wait_until_idle(0)
        self.assertIn("load average is 8.0", messages.getvalue())


class Statistics(unittest.TestCase):
    """The confidence intervals, against tables, by hand and in a simulation."""

    def test_t_quantiles(self):
        # Reference values from the usual tables.
        for degrees, expected in ((1, 12.706), (11, 2.201), (30, 2.042), (40, 2.021), (120, 1.980)):
            self.assertAlmostEqual(ab.t_975(degrees), expected, places=3)

    def test_interval_of_a_known_sample(self):
        # Mean 0.02 and standard deviation 0.01 of three changes: the margin is 4.303 * 0.01 / sqrt(3).
        mean, low, high = ab.confidence_interval([0.01, 0.02, 0.03])
        margin = 4.303 * 0.01 / math.sqrt(3)
        self.assertAlmostEqual(mean, math.expm1(0.02))
        self.assertAlmostEqual(low, math.expm1(0.02 - margin))
        self.assertAlmostEqual(high, math.expm1(0.02 + margin))

    def test_pairing_removes_a_drift_that_both_releases_share(self):
        reference = {index: 10.0 * (1.0 + 0.1 * index) for index in range(1, 13)}
        faster = {index: value * 0.97 for index, value in reference.items()}
        self.assertEqual(ab.describe(ab.relative_change(reference, faster)), "−3.0 % (−3.0 … −3.0)")
        self.assertEqual(ab.describe_interval((-0.0001, -0.005, 0.004)), "≈ 0.0 % (−0.5 … +0.4)")

    def test_same_program_twice_shows_a_difference_in_one_case_out_of_twenty(self):
        # That is what "95 %" means. Fewer false alarms would be as wrong as more: the intervals would be too wide.
        generator = random.Random(1)
        false_alarms = 0
        for _ in range(2000):
            runs = [{index: generator.gauss(100.0, 2.0) for index in range(12)} for _ in range(2)]
            false_alarms += not ab.describe(ab.relative_change(*runs)).startswith("≈")
        self.assertTrue(70 <= false_alarms <= 130, false_alarms)

    def test_unpaired_rounds_are_ignored(self):
        self.assertEqual(ab.relative_change({1: 1.0, 2: 1.0}, {2: 1.0, 3: 5.0}), {2: 0.0})
        self.assertEqual(ab.describe({1: 0.1, 2: 0.1}), "too few rounds")


class Compare(unittest.TestCase):
    """The tables, from result files that the test writes itself."""

    def write_run(self, folder: Path) -> None:
        """A run of 6 rounds in which "new" takes half the time of "old"."""
        folder.mkdir()
        # The reference is the first one, not the first in the alphabet.
        (folder / "releases.json").write_text('["old", "new"]', encoding="utf-8")
        for release, factor in (("old", 1.0), ("new", 0.5)):
            for index in range(1, 7):
                file = folder / "split-polling" / release / f"round-{index:02d}.json"
                file.parent.mkdir(parents=True, exist_ok=True)
                rows = [{"name": "x", "run_name": f"BM_PingPong_NoFill/bytes:{size}/x", "run_type": "iteration",
                         "repetitions": 1, "iterations": 50_000, "real_time": 3.0 * factor, "time_unit": "us",
                         "payload_bytes": size, "samples": 50_000, "rtt_p50_ns": 3000.0 * factor + index}
                        for size in (64, 512)]
                context = {"host_name": "my-machine", "executable": "/home/me/x", "date": "2026-12-30",
                           "cpu_model": "Test CPU", "kernel": "6.8.0", "cpus_isolated": "none"}
                file.write_text(json.dumps({"context": context, "benchmarks": rows}), encoding="utf-8")

    def output_of(self, **arguments) -> str:
        """What `tools/ab.py compare` prints."""
        arguments = {"metric": ["rtt_p50_ns"], "publish": None, **arguments}
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            ab.compare(argparse.Namespace(**arguments))
        return output.getvalue()

    def test_folder_and_published_file_give_the_same_tables(self):
        with tempfile.TemporaryDirectory() as name:
            folder, published = Path(name) / "run", Path(name) / "raw" / "ab.json"
            self.write_run(folder)
            tables = self.output_of(run=folder, publish=published)
            self.assertIn("| Benchmark | Payload | old | new |", tables)
            self.assertIn("| NoFill | 64 B | 3.00 µs | −49.9 % (−50.0 … −49.9) |", tables)
            self.assertIn("**all sizes**", tables)
            self.assertIn("Machine: Test CPU, kernel 6.8.0, isolated CPUs: none.", tables)
            self.assertEqual(tables, self.output_of(run=published))
            self.assertNotIn("my-machine", published.read_text(encoding="utf-8"))
            self.assertNotIn("/home/me", published.read_text(encoding="utf-8"))

    def test_a_size_without_a_reference_value_is_left_out(self):
        # For example the p99.9 of a large payload: a release that is just fast enough has it, the reference has not.
        def result(release: str, index: int, sizes: tuple[int, ...]) -> dict:
            rows = [{"run_name": f"BM_PingPong_FullEcho/bytes:{size}/x", "run_type": "iteration", "real_time": 1.0,
                     "time_unit": "ms", "payload_bytes": size, "samples": 20_000, "rtt_p999_ns": 1000.0}
                    for size in sizes]
            return {"release": release, "round": index, "benchmarks": rows}

        def table(reference_sizes: tuple[int, ...]) -> str:
            results = [result(release, index, sizes) for index in range(1, 7)
                       for release, sizes in (("old", reference_sizes), ("new", (64, 512, 4096)))]
            with contextlib.redirect_stderr(io.StringIO()):  # it warns about the empty files of the last case
                return "\n".join(ab.compare_configuration(["old", "new"], results, "rtt_p999_ns"))

        self.assertIn("| FullEcho | 512 B | 1.00 µs |", table((64, 512)))
        self.assertIn("| **FullEcho** | **all sizes** |", table((64, 512)))
        self.assertNotIn("4 KiB", table((64, 512)))
        self.assertNotIn("all sizes", table((64,)))
        self.assertIn("No values", table(()))


class Build(unittest.TestCase):
    """The sources that `tools/ab.py build` puts together for an older release, in a small repository of its own."""

    def test_old_release_gets_the_current_benchmark_and_keeps_its_own_pins(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]

            def commit(version: str, source: str) -> str:
                (root / "src" / "benchmark").mkdir(parents=True, exist_ok=True)
                (root / "MODULE.bazel").write_text(f'bazel_dep(name = "score_communication", version = "{version}")\n',
                                                   encoding="utf-8")
                (root / "src" / "benchmark" / "bench.cpp").write_text(source, encoding="utf-8")
                subprocess.run([*git, "add", "."], check=True)
                subprocess.run([*git, "commit", "-q", "-m", version], check=True)
                return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True,
                                      text=True).stdout.strip()

            subprocess.run([*git, "init", "-q"], check=True)
            old = commit("0.1.1", "old benchmark")
            commit("0.7.0", "current benchmark")
            (root / "user.bazelrc").write_text("build --jobs=2\n", encoding="utf-8")  # local, not in the history
            with mock.patch.object(ab, "ROOT", root), mock.patch.object(ab, "AB", root / "ab"):
                tree = ab.prepare_sources("0.1.1", old)
                self.assertEqual(ab.prepare_sources("0.7.0", "."), root)
            module_file = (tree / "MODULE.bazel").read_text(encoding="utf-8")
            self.assertEqual(ab.pinned_version(module_file, "score_communication"), "0.1.1")
            self.assertEqual((tree / "src" / "benchmark" / "bench.cpp").read_text(encoding="utf-8"),
                             "current benchmark")
            self.assertEqual((tree / "user.bazelrc").read_text(encoding="utf-8"), "build --jobs=2\n")

    def test_versions_file_fits_the_working_tree(self):
        newest = ab.read_versions()[-1]
        module_file = (ab.ROOT / "MODULE.bazel").read_text(encoding="utf-8")
        self.assertEqual((newest.label, newest.commit), (ab.pinned_version(module_file, "score_communication"), "."))

    def test_which_releases_a_run_takes(self):
        def chosen(count: int, *names: str) -> str:
            releases = [ab.Release(label, "abc1234") for label in "ABCDE"[:count]]
            with mock.patch.object(ab, "read_versions", lambda: releases):
                return "".join(release.label for release in ab.choose_releases(list(names)))

        self.assertEqual([chosen(count) for count in (2, 3, 5)], ["AB", "ABC", "ADE"])
        self.assertEqual(chosen(5, "all"), "ABCDE")
        self.assertEqual(chosen(5, "D", "B"), "BD")  # always in the order of the list, so the oldest is the reference
        with self.assertRaisesRegex(SystemExit, "does not have X"):
            chosen(5, "A", "X")

    def test_a_path_is_not_a_label(self):
        # prepare_sources() replaces the folder that carries the label.
        self.assertEqual(ab.check_label("0.7.0"), "0.7.0")
        for label in ("..", ".", "/home/me", "a/b", "../x", "-x", "a,b", "a=b", ""):
            with self.assertRaises(SystemExit):
                ab.check_label(label)


if __name__ == "__main__":
    unittest.main()
