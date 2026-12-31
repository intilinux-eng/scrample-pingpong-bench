# SPDX-License-Identifier: Apache-2.0
"""Tests for tools/new_release.py. Run them with: python3 -m unittest discover -s tools"""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ab
import new_release

MODULE_FILE = '''module(name = "benchmark")

bazel_dep(name = "rules_cc", version = "0.2.25")
bazel_dep(name = "google_benchmark", version = "1.9.5", repo_name = "com_github_google_benchmark")
bazel_dep(name = "score_baselibs", version = "0.3.0")
bazel_dep(name = "score_communication", version = "0.9.0")
'''

ITS_MODULE_FILE = '''module(name = "score_communication", version = "0.10.0")
bazel_dep(name = "rules_cc", version = "0.10.1")
bazel_dep(name = "score_baselibs", version = "0.2.21")
bazel_dep(name = "google_benchmark", version = "2.0.0", dev_dependency = True)
'''

VERSIONS = '''# A comment.
#
# Another one.

0.1.1  aaaaaaa  v0.5.0-alpha
0.9.0  .
'''


class NextRelease(unittest.TestCase):
    """Which release has its turn, from the list in the registry."""

    def test_the_first_one_after_the_newest(self):
        metadata = {"versions": ["0.11.0", "0.10.0", "0.9.0", "0.2.1"]}
        self.assertEqual(new_release.next_release(metadata, "0.9.0"), "0.10.0")
        self.assertEqual(new_release.next_release(metadata, "0.10.0"), "0.11.0")
        self.assertIsNone(new_release.next_release(metadata, "0.11.0"))

    def test_only_releases_that_are_meant_to_be_used(self):
        metadata = {"versions": ["0.11.0-rc1", "0.10.1", "0.10.0"], "yanked_versions": {"0.10.0": "broken"}}
        self.assertEqual(new_release.next_release(metadata, "0.9.0"), "0.10.1")


class Use(unittest.TestCase):
    """Switching to a new release, in a small repository of its own and without the network."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "MODULE.bazel").write_text(MODULE_FILE, encoding="utf-8")
        (self.root / "versions.txt").write_text(VERSIONS, encoding="utf-8")
        git = ["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        for command in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "0.9.0"]):
            subprocess.run([*git, *command], check=True)
        self.commit = subprocess.run([*git, "rev-parse", "--short", "HEAD"], check=True, capture_output=True,
                                     text=True).stdout.strip()
        for target, name, value in ((ab, "ROOT", self.root), (ab, "VERSIONS_FILE", self.root / "versions.txt"),
                                    (new_release, "download", lambda url: ITS_MODULE_FILE),
                                    (new_release, "s_core_releases", lambda after: {"0.9.0": "v1.1.0"})):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_both_files_are_changed(self):
        new_release.use("0.10.0")
        module_file = (self.root / "MODULE.bazel").read_text(encoding="utf-8")
        # The release itself, and what it needs in a newer version than ours. Nothing gets older, and what it needs
        # only for its own tests does not matter here.
        self.assertEqual(module_file, MODULE_FILE.replace('"0.9.0"', '"0.10.0"').replace('"0.2.25"', '"0.10.1"'))
        self.assertEqual((self.root / "versions.txt").read_text(encoding="utf-8"), VERSIONS.replace(
            "0.1.1  ", "0.1.1   ").replace("0.9.0  .\n", f"0.9.0   {self.commit}  v1.1.0\n0.10.0  .\n"))

    def test_without_the_names_of_the_s_core_releases(self):
        def fail(after: str) -> dict:
            raise OSError("no network")

        with mock.patch.object(new_release, "s_core_releases", fail), \
                contextlib.redirect_stderr(io.StringIO()) as messages:
            new_release.use("0.10.0")
        self.assertIn("no network", messages.getvalue())
        self.assertEqual(ab.read_versions()[1:], [ab.Release("0.9.0", self.commit), ab.Release("0.10.0", ".")])

    def test_refuses_what_makes_no_sense(self):
        with self.assertRaisesRegex(SystemExit, "0.9.0 is not newer than 0.9.0"):
            new_release.use("0.9.0")
        new_release.use("0.10.0")
        with self.assertRaisesRegex(SystemExit, "commit first"):  # no commit has 0.10.0 yet
            new_release.use("0.11.0")


class SCoreReleases(unittest.TestCase):
    def test_which_release_contains_which_version(self):
        tags = "".join(f"abc\trefs/tags/{name}\n" for name in ("v1.0.0", "v1.10.0", "v1.2.0", "v1.1.0", "v2.0.0-beta"))
        known_good = {"v1.1.0": "0.9.0", "v1.2.0": "0.9.0", "v1.10.0": "0.12.0"}

        def download(url: str) -> str:
            version = known_good[url.split("/")[-2]]
            return json.dumps({"modules": {"target_sw": {"score_communication": {"version": version}}}})

        with mock.patch.object(new_release.subprocess, "run", return_value=mock.Mock(stdout=tags)), \
                mock.patch.object(new_release, "download", download):
            # 0.9.0 is in two of them, and the first one counts.
            self.assertEqual(new_release.s_core_releases("v1.0.0"), {"0.9.0": "v1.1.0", "0.12.0": "v1.10.0"})


if __name__ == "__main__":
    unittest.main()
