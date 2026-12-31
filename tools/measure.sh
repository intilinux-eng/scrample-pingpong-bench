#!/usr/bin/env bash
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
#
# Measures everything that the results page shows, always in the same way. All published results are made with this
# script and with nothing else, so that every run can be compared with the ones before.
#
# Usage: tools/measure.sh <new folder> [release...]
#
# Without a release it compares the first one, the one before the newest, and the newest. That is the normal case and
# takes about 25 minutes. "all" compares every release in tools/ab_versions.txt, which takes about eight minutes for each.
#
# GitHub runs it on its ARM64 machines, see .github/workflows/measure.yml.
# docs/06-comparing-releases.md explains the method and how a run gets published.
#
# The folder gets:
#   publish/    the result files without host name and paths. They belong into site/data/raw/
#   tables.md   the same numbers as tables
#   measured/   the original files and the log

set -euo pipefail

if (($# < 1)) || [[ -e "$1" ]]; then
    echo "usage: tools/measure.sh <new folder> [release...]" >&2
    exit 1
fi
mkdir -p "$1"
out="$(cd -- "$1" && pwd)"
releases=("${@:2}")
readonly out releases
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

# run_benchmark.sh takes its settings from variables that start with BENCH_. None may come from outside, or this run
# would not be like the others.
unset "${!BENCH_@}"

echo "=== Build the releases of mw::com: ${releases[*]:-the first one, the one before the newest, and the newest}"
tools/ab.py build "${releases[@]}"

echo "=== Question 1: did mw::com get faster? The releases, measured in turns"
tools/ab.py run "${releases[@]}" --out "${out}/measured/releases"

# measure <tool> <mode> <reception> [Google Benchmark flags...], see run_benchmark.sh for the words
measure() {
    BENCH_TOOL="$1" BENCH_MODE="$2" BENCH_RECEPTION="$3" BENCH_OUT="${out}/measured/$1_$2_$3.json" \
        src/benchmark/run_benchmark.sh "${@:4}"
}

# 0.1 s per test is enough here: that is several thousand round trips. Tests that write their payload take much longer
# than that, because the writing is not part of the measured time.
echo "=== Question 2: where does the time go? All tests with the newest release, and the same without mw::com"
for mode in single split; do
    measure mwcom "${mode}" handler --benchmark_min_time=0.1s
    measure baseline "${mode}" handler --benchmark_min_time=0.1s
done
measure baseline split polling

echo "=== Tables, and copies of the files to publish"
tools/ab.py compare "${out}/measured/releases" --publish "${out}/publish/releases.json" >"${out}/tables.md"
tools/summarise_results.py --publish "${out}/publish" "${out}"/measured/*.json >>"${out}/tables.md"
cat "${out}/tables.md"
