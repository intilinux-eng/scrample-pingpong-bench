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
# Builds a benchmark with -c opt and runs it pinned to dedicated CPU cores, by default
# under the SCHED_FIFO real-time policy.
#
# Usage:
#   src/benchmark/run_benchmark.sh [extra Google Benchmark flags...]
#
# Run it as your normal user. For SCHED_FIFO it calls sudo once, to raise its own limits for real-time
# priority and locked memory. Neither the build nor the benchmark runs as root.
#
# What it does, in this order:
#   1. check the settings, and warn about everything on this machine that would spoil the numbers
#   2. build the benchmark
#   3. raise the limits for real-time priority and locked memory
#   4. remove shared memory that a run of another user has left behind
#   5. start the processes, each on its own CPU: the listeners, the Reflector, the Master
#   6. look at how all of them ended
#
# What to measure:
#   BENCH_TOOL       mwcom    = score_pingpong_bench, through score::mw::com
#                    baseline = ipc_baseline_bench, the same exchange without it
#                                                              (default: mwcom)
#   BENCH_MODE       single = Master and Reflector in one process, pinned to both cores
#                    split  = two processes, one core each     (default: single)
#   BENCH_RECEPTION  handler = sleep until notified
#                    polling = keep looking, never sleep       (default: handler)
#   BENCH_LISTENERS  additional subscribers that receive every ping, 0-4 in single mode,
#                    0-7 (a process each) in split mode        (default: 0)
#
# Where and how:
#   BENCH_CORES      "<master>,<reflector>" CPU ids            (default: 2,3)
#   BENCH_LISTENER_CORES  CPU list for the listener processes
#                    (default: all CPUs except BENCH_CORES and their hyper-threads)
#   BENCH_SCHED      fifo  = SCHED_FIFO and locked memory, needs sudo
#                    other = the normal scheduler, no sudo
#                    (default: fifo, but other for polling, see below)
#   BENCH_RT_PRIO    SCHED_FIFO priority, 1-99                 (default: 99)
#   BENCH_REPS       --benchmark_repetitions                   (default: 5)
#
# Output:
#   BENCH_FORMAT     json | csv                                (default: json)
#   BENCH_OUT        result file
#                    (default: benchmark_results/<tool>_<mode>_<reception>_<time>.<format>)
#
# Build:
#   BAZEL_CONFIG     Bazel --config, see .bazelrc              (default: host)
#   BENCH_BINARY     run this executable and do not build. tools/ab.py uses it.
#   BENCH_MANIFEST   mw_com_config.json to use                 (default: etc/mw_com_config.json,
#                    or etc/mw_com_config_fanout.json with listeners)
#   BENCH_CONTEXT    more "key=value,key=value" for the context block of the result file
#
# For clean numbers, isolate the cores at boot, e.g.
#   isolcpus=2,3 nohz_full=2,3 rcu_nocbs=2,3
# and select the "performance" cpufreq governor. The script warns if either is missing.
#
# Why polling does not use SCHED_FIFO: a thread that never sleeps and that nothing may preempt
# starves everything else on its CPU, kernel threads included. The kernel defends itself by
# pausing it for up to 50 ms per second, which would end up in the results. On an isolated core
# nothing competes with the benchmark anyway.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
readonly SCRIPT_DIR REPO_ROOT

readonly TOOL="${BENCH_TOOL:-mwcom}"
readonly MODE="${BENCH_MODE:-single}"
readonly RECEPTION="${BENCH_RECEPTION:-handler}"
readonly LISTENERS="${BENCH_LISTENERS:-0}"
readonly CORES="${BENCH_CORES:-2,3}"
readonly RT_PRIO="${BENCH_RT_PRIO:-99}"
readonly FORMAT="${BENCH_FORMAT:-json}"
readonly REPS="${BENCH_REPS:-5}"
readonly BAZEL_CONFIG="${BAZEL_CONFIG:-host}"

# die <text>: ends the script. cleanup() below then stops what is still running.
die() {
    echo "error: $*" >&2
    exit 1
}

warn() {
    echo "warning: $*" >&2
}

# expand_cpu_list <list>: "2-4,8" -> "2 3 4 8"
expand_cpu_list() {
    local part cpu cpus=()
    local IFS=','
    for part in $1; do
        for ((cpu = ${part%-*}; cpu <= ${part#*-}; cpu++)); do
            cpus+=("${cpu}")
        done
    done
    IFS=' '
    echo "${cpus[*]}"
}

# cpu_in_list <cpu> <list>, where <list> is a kernel CPU list such as "2-3,8".
cpu_in_list() {
    [[ " $(expand_cpu_list "$2") " == *" $1 "* ]]
}

# pinned_version <module>: the version of a Bazel module that MODULE.bazel asks for, or "unknown".
pinned_version() {
    local version
    version="$(sed -nE "s/^bazel_dep\(name = \"$1\", version = \"([^\"]+)\".*/\1/p" "${REPO_ROOT}/MODULE.bazel")"
    echo "${version:-unknown}"
}

# --- 1. Check the settings and the machine ------------------------------------

[[ "${TOOL}" == "mwcom" || "${TOOL}" == "baseline" ]] || die "BENCH_TOOL must be 'mwcom' or 'baseline'"
[[ "${MODE}" == "single" || "${MODE}" == "split" ]] || die "BENCH_MODE must be 'single' or 'split'"
[[ "${RECEPTION}" == "handler" || "${RECEPTION}" == "polling" ]] || die "BENCH_RECEPTION must be 'handler' or 'polling'"
[[ "${FORMAT}" == "json" || "${FORMAT}" == "csv" ]] || die "BENCH_FORMAT must be 'json' or 'csv'"
[[ "${CORES}" =~ ^[0-9]+,[0-9]+$ ]] || die "BENCH_CORES must be '<master>,<reflector>', got '${CORES}'"
[[ "${RT_PRIO}" =~ ^[1-9][0-9]?$ ]] || die "BENCH_RT_PRIO must be 1-99"
[[ "${LISTENERS}" =~ ^[0-7]$ ]] || die "BENCH_LISTENERS must be 0-7"

# Settings whose default depends on other settings.
default_sched="fifo"
[[ "${RECEPTION}" == "handler" ]] || default_sched="other"
readonly SCHED="${BENCH_SCHED:-${default_sched}}"
[[ "${SCHED}" == "fifo" || "${SCHED}" == "other" ]] || die "BENCH_SCHED must be 'fifo' or 'other'"

default_manifest="${SCRIPT_DIR}/etc/mw_com_config.json"
((LISTENERS == 0)) || default_manifest="${SCRIPT_DIR}/etc/mw_com_config_fanout.json"
readonly MANIFEST="${BENCH_MANIFEST:-${default_manifest}}"
[[ -r "${MANIFEST}" ]] || die "manifest ${MANIFEST} not found"

default_name="${TOOL}_${MODE}_${RECEPTION}"
((LISTENERS == 0)) || default_name+="_${LISTENERS}listeners"
readonly OUT="${BENCH_OUT:-${REPO_ROOT}/benchmark_results/${default_name}_$(date +%Y%m%dT%H%M%S).${FORMAT}}"

if ((LISTENERS > 0)); then
    [[ "${TOOL}" == "mwcom" ]] || die "the baseline has no listeners"
    [[ "${MODE}" == "split" || "${RECEPTION}" == "handler" ]] ||
        die "polling listeners need a CPU each: use BENCH_MODE=split"
fi

case "${TOOL}" in
    mwcom) readonly TARGET_NAME="score_pingpong_bench" ;;
    baseline) readonly TARGET_NAME="ipc_baseline_bench" ;;
esac
readonly TARGET="//src/benchmark:${TARGET_NAME}"
readonly BINARY="${BENCH_BINARY:-${REPO_ROOT}/bazel-bin/src/benchmark/${TARGET_NAME}}"

readonly MASTER_CORE="${CORES%,*}"
readonly REFLECTOR_CORE="${CORES#*,}"
[[ "${MASTER_CORE}" != "${REFLECTOR_CORE}" ]] || die "BENCH_CORES must name two different cores"

# Better to fail now than after a build of several minutes.
required_tools=(taskset)
[[ "${SCHED}" == "other" ]] || required_tools+=(chrt)
[[ -n "${BENCH_BINARY:-}" ]] || required_tools+=(bazel)
((LISTENERS == 0)) || required_tools+=(python3)
for tool in "${required_tools[@]}"; do
    command -v "${tool}" >/dev/null 2>&1 || die "'${tool}' not found in PATH"
done

# Isolated CPUs are those that the scheduler leaves alone (boot option isolcpus). What runs on other CPUs is
# interrupted by whatever else the machine has to do.
isolated=""
if [[ -r /sys/devices/system/cpu/isolated ]]; then
    isolated="$(</sys/devices/system/cpu/isolated)"
fi

isolated_cores=0
for core in "${MASTER_CORE}" "${REFLECTOR_CORE}"; do
    [[ -d "/sys/devices/system/cpu/cpu${core}" ]] || die "CPU ${core} does not exist on this machine"

    if cpu_in_list "${core}" "${isolated}"; then
        isolated_cores=$((isolated_cores + 1))
    else
        warn "CPU ${core} is not isolated (isolcpus=); other tasks can preempt the benchmark"
    fi

    governor_file="/sys/devices/system/cpu/cpu${core}/cpufreq/scaling_governor"
    if [[ -r "${governor_file}" && "$(<"${governor_file}")" != "performance" ]]; then
        warn "CPU ${core} uses the '$(<"${governor_file}")' governor; 'performance' gives steadier latency"
    fi
done

siblings_file="/sys/devices/system/cpu/cpu${MASTER_CORE}/topology/thread_siblings_list"
if [[ -r "${siblings_file}" ]] && cpu_in_list "${REFLECTOR_CORE}" "$(<"${siblings_file}")"; then
    warn "CPUs ${CORES} are two hyper-threads of one core; they compete for its execution units"
fi

# Checked in a virtual machine booted with isolcpus, see docs/04: every thread stays on the CPU on which the
# process was started, and the "message between two cores" is a context switch on one.
if [[ "${MODE}" == "single" && "${RECEPTION}" == "handler" && "${SCHED}" == "other" ]] && ((isolated_cores == 2)); then
    warn "the normal scheduler does not spread threads over isolated CPUs, so all threads of this process" \
        "will share one. Use BENCH_SCHED=fifo, BENCH_MODE=split, or cores that are not isolated"
fi

# --- 2. Build (as the invoking user) ------------------------------------------

cd "${REPO_ROOT}"
if [[ -z "${BENCH_BINARY:-}" ]]; then
    echo ">> bazel build -c opt --config=${BAZEL_CONFIG} ${TARGET}"
    bazel build -c opt --config="${BAZEL_CONFIG}" "${TARGET}"
fi
[[ -x "${BINARY}" ]] || die "${BINARY} is missing or not executable"

# A build leaves the machine busy and hot for minutes, which shows up in p99.9 and max. A load of up to 2 can come
# from the previous run of this script.
read -r load _ </proc/loadavg
if ((${load%.*} >= 2)); then
    warn "the load average is ${load}. For a clean tail wait until it has dropped, and run again"
fi

# --- 3. Description of the run, and limits for real time ------------------------

# What the binary cannot know about itself. The rest of the context block (kernel, governor, scheduler,
# isolated CPUs, ...) is added by the program.
context="reflector_cpu=${REFLECTOR_CORE},listener_processes=0"
if [[ "${MODE}" == "split" ]]; then
    context="reflector_cpu=${REFLECTOR_CORE},listener_processes=${LISTENERS}"
fi
if [[ -z "${BENCH_BINARY:-}" ]]; then
    commit="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    if [[ "${commit}" != "unknown" ]] &&
        ! git diff --quiet HEAD -- src/benchmark MODULE.bazel .bazelrc 2>/dev/null; then
        commit+="-modified"
    fi
    context+=",commit=${commit}"
    context+=",score_communication=$(pinned_version score_communication)"
    context+=",score_baselibs=$(pinned_version score_baselibs)"
fi
if [[ -n "${BENCH_CONTEXT:-}" ]]; then
    context+=",${BENCH_CONTEXT}"
fi

# Whether this shell, and with it every program it starts, may use SCHED_FIFO and lock its memory.
has_realtime_limits() {
    local priority
    priority="$(ulimit -r)"
    [[ "${priority}" == "unlimited" ]] || ((priority >= RT_PRIO)) || return 1
    [[ "$(ulimit -l)" == "unlimited" ]]
}

# Raising the limits of this shell is enough to do both as a normal user. Running the benchmark itself as root would
# work too, but it would leave files in /dev/shm that a later run without root cannot replace.
scheduling=()
if [[ "${SCHED}" == "fifo" ]]; then
    scheduling=(chrt -f "${RT_PRIO}")
    if ((EUID != 0)) && ! has_realtime_limits; then
        command -v sudo >/dev/null 2>&1 ||
            die "SCHED_FIFO needs sudo, which is not installed. BENCH_SCHED=other works without"
        echo ">> sudo prlimit, to allow this script real-time priority and locked memory"
        sudo prlimit --pid "$$" --rtprio="${RT_PRIO}" --memlock=unlimited ||
            die "cannot raise the limits. BENCH_SCHED=other works without"
    fi
fi

# --- 4. Leftovers of earlier runs -------------------------------------------------

# mw::com leaves shared memory behind when a provider stops before its consumers (docs/05). The next run
# normally replaces it. It cannot if the files belong to another user, for example to root after a run with sudo,
# because only the owner may delete a file in /dev/shm.
if [[ "${TOOL}" == "mwcom" ]]; then
    if pgrep -f 'score_pingpong_bench .*--role=' >/dev/null; then
        die "another score_pingpong_bench is running, see: pgrep -af score_pingpong_bench"
    fi
    for file in /dev/shm/lola-*-000000000000643[34]-* /tmp/mw_com_lola/partial_restart/*-000000000000643[34]-*; do
        if [[ -e "${file}" && ! -O "${file}" ]]; then
            echo ">> removing ${file}, left behind by a run as another user"
            if ((EUID == 0)); then
                rm -f -- "${file}"
            else
                sudo rm -f -- "${file}" || die "cannot remove ${file}"
            fi
        fi
    done
fi

# --- 5. Run ---------------------------------------------------------------------

mkdir -p "$(dirname -- "${OUT}")"
scratch="$(mktemp -d)"

common_args=("--reception=${RECEPTION}")
[[ "${TOOL}" == "baseline" ]] || common_args+=("--service_instance_manifest=${MANIFEST}")
benchmark_args=(
    "--benchmark_out=${OUT}"
    "--benchmark_out_format=${FORMAT}"
    "--benchmark_repetitions=${REPS}"
    "--benchmark_context=${context}"
)
# With polling a round trip is about ten times faster, so 0.1 s gives at least as many samples as the default of
# 0.5 s does with handlers. The default would take very long: BM_PingPong writes its payload outside the timed
# region, and half a second of round trips at 10 MiB comes with minutes of writing.
[[ "${RECEPTION}" == "handler" ]] || benchmark_args+=("--benchmark_min_time=0.1s")
benchmark_args+=("$@")

# launch_on <cpu list> <arguments...>: sets `launch` to the command that runs the benchmark under the requested
# scheduler, pinned to these CPUs. It does not run the command itself: in the background, a function runs in a
# subshell, and killing the subshell would leave the benchmark behind.
launch=()
launch_on() {
    local cpu_list="$1"
    shift
    launch=(taskset -c "${cpu_list}" "${scheduling[@]}" "${BINARY}" "$@")
}

# Whatever happens, no process stays behind. The trap calls cleanup() on every way out of this script, also after
# die() and after Ctrl+C. A process that has been waited for already is taken off these lists.
listener_pids=()
reflector_pid=""
cleanup() {
    local pid pids=("${listener_pids[@]}")
    [[ -z "${reflector_pid}" ]] || pids+=("${reflector_pid}")
    for pid in "${pids[@]}"; do
        kill -TERM "${pid}" 2>/dev/null || true
    done
    for pid in "${pids[@]}"; do
        wait "${pid}" 2>/dev/null || true
    done
    rm -rf -- "${scratch}"
}
trap cleanup EXIT

# manifest_for_listener <n>: prints the manifest with an application id of its own for listener n.
#
# mw::com keeps a recovery log per application id, so that a program can clean up after its own crash. Two running
# programs with the same id look like one program that was restarted: the log of the first is rolled back while it is
# still in use, and one of the two aborts. Without an id in the manifest mw::com takes the number of the Linux user,
# which the Reflector and all listeners have in common. So every listener gets that number plus its own.
manifest_for_listener() {
    python3 - "${MANIFEST}" "$1" <<'PYTHON'
import json
import os
import sys

with open(sys.argv[1], encoding="utf-8") as file:
    manifest = json.load(file)
settings = manifest["global"]
settings["applicationID"] = settings.get("applicationID", os.getuid()) + int(sys.argv[2])
json.dump(manifest, sys.stdout, indent=2)
PYTHON
}

# All online CPUs that are neither benchmark cores nor their hyper-threads.
default_listener_cores() {
    local cpu busy="" cores=()
    for cpu in "${MASTER_CORE}" "${REFLECTOR_CORE}"; do
        busy+="${busy:+,}${cpu}"
        siblings_file="/sys/devices/system/cpu/cpu${cpu}/topology/thread_siblings_list"
        [[ ! -r "${siblings_file}" ]] || busy+=",$(<"${siblings_file}")"
    done
    for cpu in $(expand_cpu_list "$(</sys/devices/system/cpu/online)"); do
        cpu_in_list "${cpu}" "${busy}" || cores+=("${cpu}")
    done
    local IFS=','
    echo "${cores[*]}"
}

echo ">> ${TARGET_NAME}: ${MODE}, ${RECEPTION}, CPUs ${CORES}," \
    "${SCHED}${scheduling:+ ${RT_PRIO}}, ${LISTENERS} listener(s)"

status=0
if [[ "${MODE}" == "single" ]]; then
    single_args=(--role=both)
    if [[ "${RECEPTION}" == "polling" || "${TOOL}" == "baseline" ]]; then
        single_args+=("--cores=${CORES}")
    fi
    ((LISTENERS == 0)) || single_args+=("--listeners=${LISTENERS}")
    launch_on "${CORES}" "${single_args[@]}" "${common_args[@]}" "${benchmark_args[@]}"
    "${launch[@]}" || status=$?
else
    if ((LISTENERS > 0)); then
        listener_cores="${BENCH_LISTENER_CORES:-$(default_listener_cores)}"
        [[ -n "${listener_cores}" ]] || die "no CPU is left for the listeners, set BENCH_LISTENER_CORES"
        for ((listener = 1; listener <= LISTENERS; listener++)); do
            manifest_for_listener "${listener}" >"${scratch}/listener_${listener}.json"
            launch_on "${listener_cores}" --role=listener "--reception=${RECEPTION}" \
                "--service_instance_manifest=${scratch}/listener_${listener}.json"
            "${launch[@]}" &
            listener_pids+=("$!")
        done
        # mw::com notifies processes in the order of their process ids. Started last, the Reflector is the last
        # in line, and the round trip shows what the last subscriber has to wait for.
        sleep 1
    fi

    launch_on "${REFLECTOR_CORE}" --role=reflector "${common_args[@]}"
    "${launch[@]}" &
    reflector_pid=$!
    launch_on "${MASTER_CORE}" --role=master "${common_args[@]}" "${benchmark_args[@]}"
    "${launch[@]}" || status=$?

    # --- 6. How did the others end? ---
    #
    # A process that crashed would otherwise go unnoticed, and the result would describe something else than what was
    # asked for. The baseline's Reflector ends together with its Master, all programs that use mw::com wait for a
    # signal.
    if ((status == 0)); then
        pid="${reflector_pid}"
        reflector_pid=""
        [[ "${TOOL}" == "baseline" ]] || kill -TERM "${pid}" 2>/dev/null || true
        wait "${pid}" || die "the Reflector exited with status $?"
        for ((listener = 1; listener <= LISTENERS; listener++)); do
            pid="${listener_pids[0]}"
            listener_pids=("${listener_pids[@]:1}")
            kill -TERM "${pid}" 2>/dev/null || true
            wait "${pid}" || die "listener ${listener} exited with status $?"
        done
    fi
fi

if ((status != 0)); then
    die "benchmark exited with status ${status}"
fi
echo ">> results written to ${OUT}"
