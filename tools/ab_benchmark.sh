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
#
# Compares the benchmark across S-CORE versions (or any two builds) on one machine.
#
# Usage:
#   tools/ab_benchmark.sh <label>=<git ref or binary> <label>=<git ref or binary> [...]
#
# Example, the three platform releases this repository has been built against:
#   tools/ab_benchmark.sh v0.5.0-alpha=4f2c959 v0.10.0=ff41bd7 v1.0.0=HEAD
#
# A git ref is checked out into its own worktree and built there, so it uses the S-CORE versions and
# flags of that commit. pingpong_bench.cpp and the manifest always come from the current checkout:
# every version is measured by the same code. The first label is the baseline.
#
# The runs are interleaved and the order rotates (A B C, B C A, ...), so that a slow drift of the
# machine, such as heat, hits every version instead of only the last one.
#
# Run it as your normal user. With BENCH_RT=1 it calls sudo once, to raise its own real-time and
# memory-lock limits; the benchmark itself never runs as root.
#
# Environment:
#   BENCH_CORES     "<master>,<reflector>" CPU ids                 (default: 2,3)
#   BENCH_MODE      single | split, as in run_benchmark.sh         (default: single)
#   BENCH_ROUNDS    runs per version                               (default: 5)
#   BENCH_FILTER    --benchmark_filter                             (default: BM_PingPong_NoFill)
#   BENCH_MIN_TIME  --benchmark_min_time                           (default: 0.5s)
#   BENCH_RT        1 = SCHED_FIFO at BENCH_RT_PRIO, 0 = normal    (default: 0)
#   BENCH_RT_PRIO   SCHED_FIFO priority, 1-99                      (default: 99)
#   BENCH_SETTLE    seconds to wait at most for load < 1           (default: 300)
#   BENCH_OUT_DIR   results  (default: benchmark_results/ab_<timestamp>)
#   BENCH_WORKTREES where git refs are built  (default: ~/.cache/scrample-pingpong-ab)

set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT
readonly SOURCE="src/benchmark/pingpong_bench.cpp"
readonly MANIFEST="${REPO_ROOT}/src/benchmark/etc/mw_com_config.json"
readonly TARGET="//src/benchmark:score_pingpong_bench"

readonly CORES="${BENCH_CORES:-2,3}"
readonly MODE="${BENCH_MODE:-single}"
readonly ROUNDS="${BENCH_ROUNDS:-5}"
readonly FILTER="${BENCH_FILTER:-BM_PingPong_NoFill}"
readonly MIN_TIME="${BENCH_MIN_TIME:-0.5s}"
readonly RT="${BENCH_RT:-0}"
readonly RT_PRIO="${BENCH_RT_PRIO:-99}"
readonly SETTLE="${BENCH_SETTLE:-300}"
readonly WORKTREES="${BENCH_WORKTREES:-${XDG_CACHE_HOME:-${HOME}/.cache}/scrample-pingpong-ab}"

die() {
    echo "error: $*" >&2
    exit 1
}

warn() {
    echo "warning: $*" >&2
}

# --- Validate the request -----------------------------------------------------

(($# >= 2)) || die "give at least two <label>=<git ref or binary> arguments"
[[ "${CORES}" =~ ^[0-9]+,[0-9]+$ ]] || die "BENCH_CORES must be '<master>,<reflector>', got '${CORES}'"
[[ "${MODE}" == "single" || "${MODE}" == "split" ]] || die "BENCH_MODE must be 'single' or 'split'"
[[ "${ROUNDS}" =~ ^[1-9][0-9]*$ ]] || die "BENCH_ROUNDS must be a positive number"
[[ "${SETTLE}" =~ ^[0-9]+$ ]] || die "BENCH_SETTLE must be a number of seconds"
[[ "${RT}" == "0" || "${RT}" == "1" ]] || die "BENCH_RT must be 0 or 1"
[[ "${RT_PRIO}" =~ ^[1-9][0-9]?$ ]] || die "BENCH_RT_PRIO must be 1-99"

readonly MASTER_CORE="${CORES%,*}"
readonly REFLECTOR_CORE="${CORES#*,}"
[[ "${MASTER_CORE}" != "${REFLECTOR_CORE}" ]] || die "BENCH_CORES must name two different cores"

core_id() {
    cat "/sys/devices/system/cpu/cpu$1/topology/"{physical_package_id,core_id} 2>/dev/null | tr '\n' ':'
}
for core in "${MASTER_CORE}" "${REFLECTOR_CORE}"; do
    [[ -d "/sys/devices/system/cpu/cpu${core}" ]] || die "CPU ${core} does not exist on this machine"
    governor_file="/sys/devices/system/cpu/cpu${core}/cpufreq/scaling_governor"
    if [[ -r "${governor_file}" && "$(<"${governor_file}")" != "performance" ]]; then
        warn "CPU ${core} uses the '$(<"${governor_file}")' governor; 'performance' gives steadier latency"
    fi
done
if [[ -n "$(core_id "${MASTER_CORE}")" && "$(core_id "${MASTER_CORE}")" == "$(core_id "${REFLECTOR_CORE}")" ]]; then
    warn "CPUs ${CORES} are two hyper-threads of one physical core; pick two physical cores"
fi

labels=()
targets=()
for argument in "$@"; do
    [[ "${argument}" == ?*=?* ]] || die "expected <label>=<git ref or binary>, got '${argument}'"
    label="${argument%%=*}"
    # The label becomes a file and a directory name.
    [[ "${label}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "label '${label}' may only contain A-Z a-z 0-9 . _ -"
    for known in "${labels[@]}"; do
        [[ "${known}" != "${label}" ]] || die "label '${label}' is used twice"
    done
    labels+=("${label}")
    targets+=("${argument#*=}")
done

# --- Build (git refs only) ----------------------------------------------------

binaries=()
sources=()
for index in "${!labels[@]}"; do
    target="${targets[index]}"
    if [[ -f "${target}" && -x "${target}" ]]; then
        binaries+=("$(realpath -- "${target}")")
        sources+=("binary ${target}")
        continue
    fi

    commit="$(git -C "${REPO_ROOT}" rev-parse --verify --quiet "${target}^{commit}")" ||
        die "'${target}' is neither an executable file nor a git ref"
    tree="${WORKTREES}/${labels[index]}"
    if [[ -e "${tree}" ]]; then
        # -f drops the pingpong_bench.cpp that an earlier run copied into this scratch worktree.
        git -C "${tree}" checkout --quiet --detach -f "${commit}"
    else
        mkdir -p "${WORKTREES}"
        git -C "${REPO_ROOT}" worktree prune
        git -C "${REPO_ROOT}" worktree add --quiet --detach "${tree}" "${commit}"
    fi
    cp -- "${REPO_ROOT}/${SOURCE}" "${tree}/${SOURCE}"

    echo ">> building ${labels[index]} (${commit:0:7}) in ${tree}"
    (cd "${tree}" && bazel build -c opt --config=host "${TARGET}")
    # Run it from the worktree: a copy could lose shared libraries found relative to the binary.
    binaries+=("${tree}/bazel-bin/src/benchmark/score_pingpong_bench")
    sources+=("commit ${commit:0:7}")
done

# --- Prepare --------------------------------------------------------------------

OUT_DIR="${BENCH_OUT_DIR:-${REPO_ROOT}/benchmark_results/ab_$(date +%Y%m%dT%H%M%S)}"
readonly OUT_DIR
mkdir -p "${OUT_DIR}"
[[ -z "$(ls -A "${OUT_DIR}")" ]] || die "${OUT_DIR} is not empty"

scheduler=()
if [[ "${RT}" == "1" ]]; then
    # Raising the limits of this shell lets its children use SCHED_FIFO and mlockall() without root.
    as_root=()
    ((EUID == 0)) || as_root=(sudo)
    "${as_root[@]}" prlimit --pid "$$" --rtprio=99:99 --memlock=unlimited:unlimited ||
        die "could not raise the real-time limits; run without BENCH_RT=1"
    scheduler=(chrt -f "${RT_PRIO}")
fi

# A build raises the load for minutes. Measuring straight after it would favour the last version.
deadline=$((SECONDS + SETTLE))
read -r load _ </proc/loadavg
while ((${load%.*} >= 1 && SECONDS < deadline)); do
    echo ">> load average is ${load}, waiting for it to drop below 1"
    sleep 10
    read -r load _ </proc/loadavg
done
((${load%.*} < 1)) || warn "load average is still ${load}; do not trust p99.9"

{
    echo "date: $(date --iso-8601=seconds)"
    echo "kernel: $(uname -r)"
    echo "cpu: $(sed -n 's/^model name[^:]*: //p' /proc/cpuinfo | head -n 1)"
    echo "governor: $(cat "/sys/devices/system/cpu/cpu${MASTER_CORE}/cpufreq/scaling_governor" 2>/dev/null || echo unknown)"
    echo "isolated cpus: $(cat /sys/devices/system/cpu/isolated 2>/dev/null || true)"
    echo "load at start: ${load}"
    echo "topology: ${MODE}, cores ${CORES}"
    echo "scheduler: ${scheduler[*]:-normal}"
    echo "rounds: ${ROUNDS}, min time ${MIN_TIME}, filter ${FILTER}"
    echo "harness: $(git -C "${REPO_ROOT}" describe --always --dirty 2>/dev/null || echo unknown)"
    for index in "${!labels[@]}"; do
        echo "version ${labels[index]}: ${sources[index]}"
    done
} >"${OUT_DIR}/setup.txt"

# --- Run ------------------------------------------------------------------------

reflector_pid=""
stop_reflector() {
    local pid="${reflector_pid}"
    reflector_pid=""
    [[ -n "${pid}" ]] || return 0
    kill -TERM "${pid}" 2>/dev/null || true
    wait "${pid}"
}
trap 'stop_reflector || true' EXIT

# run_once <binary> <output file without extension>
run_once() {
    local binary="$1" out="$2"
    local common=("--service_instance_manifest=${MANIFEST}")
    local flags=("--benchmark_filter=${FILTER}" "--benchmark_min_time=${MIN_TIME}"
        "--benchmark_out=${out}.json" "--benchmark_out_format=json")

    if [[ "${MODE}" == "single" ]]; then
        taskset -c "${CORES}" "${scheduler[@]}" "${binary}" --role=both "${common[@]}" "${flags[@]}" \
            >"${out}.log" 2>&1 || return 1
    else
        taskset -c "${REFLECTOR_CORE}" "${scheduler[@]}" "${binary}" --role=reflector "${common[@]}" \
            >"${out}.reflector.log" 2>&1 &
        reflector_pid=$!
        taskset -c "${MASTER_CORE}" "${scheduler[@]}" "${binary}" --role=master "${common[@]}" "${flags[@]}" \
            >"${out}.log" 2>&1 || return 1
        stop_reflector || return 1
    fi
}

count="${#labels[@]}"
for ((round = 1; round <= ROUNDS; ++round)); do
    for ((step = 0; step < count; ++step)); do
        index=$(((round - 1 + step) % count))
        out="${OUT_DIR}/${labels[index]}.${round}"
        echo ">> round ${round}/${ROUNDS}: ${labels[index]}"
        if ! run_once "${binaries[index]}" "${out}"; then
            tail -n 15 "${out}"*.log >&2
            die "${labels[index]} failed in round ${round}, see ${OUT_DIR}"
        fi
    done
done

"${REPO_ROOT}/tools/compare_ab.py" "${OUT_DIR}" "${labels[@]}" | tee "${OUT_DIR}/comparison.md"
echo ">> results in ${OUT_DIR}"
