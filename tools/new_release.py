#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Finds out whether there is a release of mw::com that was not measured yet, and switches the benchmark to it.

    tools/new_release.py                print the next release to measure, or nothing if there is none
    tools/new_release.py --use 0.8.0    make 0.8.0 the newest one, in MODULE.bazel and tools/ab_versions.txt

mw::com is in the S-CORE module score_communication. The benchmark gets it from the Bazel registry of S-CORE, so that is
where this tool looks. The workflow .github/workflows/measure.yml starts it every week.
"""

import argparse
import json
import re
import subprocess
import sys
import urllib.request

import ab
import summarise_results

MODULE = "score_communication"
REGISTRY = "https://raw.githubusercontent.com/eclipse-score/bazel_registry/main/modules"

# An S-CORE release is a list of modules with their versions, in the file known_good.json of this repository.
S_CORE = "eclipse-score/reference_integration"

# A dependency in a MODULE.bazel: bazel_dep(name = "rules_cc", version = "0.2.25")
DEPENDENCY = re.compile(r'^bazel_dep\(name = "(?P<name>[^"]+)", version = "(?P<version>[^"]+)"(?P<rest>.*)',
                        re.MULTILINE)


def download(url: str) -> str:
    with urllib.request.urlopen(url, timeout=30) as answer:
        return answer.read().decode("utf-8")


def order(version: str) -> tuple[int, ...]:
    """For sorting versions. They are numbers and not text: 0.10.0 comes after 0.9.0."""
    return tuple(int(number) for number in re.findall(r"\d+", version))


def next_release(metadata: dict, newest: str) -> str | None:
    """The first release after `newest`, from the metadata.json of the registry.

    If there are several, they are measured one after the other, so that none is left out. Something like 0.9.0-rc1 is
    no release, and a yanked version was taken back by its makers.
    """
    releases = [version for version in metadata["versions"]
                if re.fullmatch(r"\d+\.\d+\.\d+", version) and version not in metadata.get("yanked_versions", {})]
    return min((version for version in releases if order(version) > order(newest)), key=order, default=None)


def with_release(module_file: str, release: str, its_module_file: str) -> str:
    """The text of our MODULE.bazel, changed to this release of mw::com.

    `its_module_file` is the MODULE.bazel of the release itself. It says which versions of other modules it needs. Where
    ours are older, Bazel would take the newer ones anyway and warn about it, so they are raised here too.
    """
    needed = {dependency["name"]: dependency["version"] for dependency in DEPENDENCY.finditer(its_module_file)
              if "dev_dependency" not in dependency["rest"]}  # those are for its own tests and do not reach us
    needed[MODULE] = release

    def raised(dependency: re.Match) -> str:
        ours, theirs = dependency["version"], needed.get(dependency["name"], "0")
        return dependency[0].replace(f'"{ours}"', f'"{theirs}"') if order(theirs) > order(ours) else dependency[0]

    return DEPENDENCY.sub(raised, module_file)


def with_line(versions_file: str, releases: list[ab.Release]) -> str:
    """The text of tools/ab_versions.txt with these releases, below the comment that it starts with."""
    comment = [line for line in versions_file.splitlines() if line.startswith("#")]
    widths = [max(len(release[column]) for release in releases) for column in range(2)]
    lines = [f"{label:<{widths[0]}}  {commit:<{widths[1]}}  {s_core}".rstrip() for label, commit, s_core in releases]
    return "\n".join([*comment, "", *lines]) + "\n"


def s_core_releases(after: str) -> dict[str, str]:
    """{version of mw::com: the S-CORE release that contains it}, for all S-CORE releases that came after `after`."""
    tags = subprocess.run(["git", "ls-remote", "--tags", "--refs", f"https://github.com/{S_CORE}"], check=True,
                          stdout=subprocess.PIPE, text=True).stdout.split()[1::2]
    names = (tag.removeprefix("refs/tags/") for tag in tags)
    newer = (name for name in names if re.fullmatch(r"v\d+\.\d+\.\d+", name) and order(name) > order(after))
    found: dict[str, str] = {}
    for name in sorted(newer, key=order):
        modules = json.loads(download(f"https://raw.githubusercontent.com/{S_CORE}/{name}/known_good.json"))["modules"]
        found.setdefault(modules["target_sw"][MODULE]["version"], name)
    return found


def use(release: str) -> None:
    """Changes the two files. Everything else in the repository stays as it is."""
    releases = ab.read_versions()
    before = releases[-1]
    if order(release) <= order(before.label):
        raise SystemExit(f"{release} is not newer than {before.label}, the last one in {ab.VERSIONS_FILE}")
    # The working tree moves on, so from now on the release before is selected by the last commit that has it.
    if ab.pinned_version(ab.git("show", "HEAD:MODULE.bazel").decode(), MODULE) != before.label:
        raise SystemExit(f"commit first: the last commit does not use {before.label} yet")
    commit = ab.git("rev-parse", "--short", "HEAD").decode().strip()
    releases[-1:] = [before._replace(commit=commit), ab.Release(release, ".")]

    # The names of the S-CORE releases are only for the readers. Without them everything works too.
    try:
        names = s_core_releases(after=max((known.s_core for known in releases if known.s_core), key=order))
        releases = [known if known.s_core else known._replace(s_core=names.get(known.label, "")) for known in releases]
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        summarise_results.warn(f"could not find out which S-CORE release has which version: {error!r}")

    module_path = ab.ROOT / "MODULE.bazel"
    its_module_file = download(f"{REGISTRY}/{MODULE}/{release}/MODULE.bazel")
    module_path.write_text(with_release(module_path.read_text(encoding="utf-8"), release, its_module_file),
                           encoding="utf-8")
    ab.VERSIONS_FILE.write_text(with_line(ab.VERSIONS_FILE.read_text(encoding="utf-8"), releases), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--use", metavar="RELEASE", help="make this release the newest one, for example 0.8.0")
    args = parser.parse_args()
    if args.use:
        use(args.use)
        return 0
    metadata = json.loads(download(f"{REGISTRY}/{MODULE}/metadata.json"))
    if release := next_release(metadata, ab.read_versions()[-1].label):
        print(release)
    return 0


if __name__ == "__main__":
    sys.exit(main())
