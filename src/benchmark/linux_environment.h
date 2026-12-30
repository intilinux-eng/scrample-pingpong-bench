/********************************************************************************
 * Copyright (c) 2026 Contributors to the Eclipse Foundation
 *
 * See the NOTICE file(s) distributed with this work for additional
 * information regarding copyright ownership.
 *
 * This program and the accompanying materials are made available under the
 * terms of the Apache License Version 2.0 which is available at
 * https://www.apache.org/licenses/LICENSE-2.0
 *
 * SPDX-License-Identifier: Apache-2.0
 ********************************************************************************/

// The machine side of a measurement: memory locking, thread placement, and a description of the
// machine that goes into every result file. Shared by the two benchmarks in this package.

#ifndef SRC_BENCHMARK_LINUX_ENVIRONMENT_H
#define SRC_BENCHMARK_LINUX_ENVIRONMENT_H

#include <benchmark/benchmark.h>

#include <sched.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/utsname.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <set>
#include <sstream>
#include <string>
#include <string_view>

namespace pingpong
{

// ---------------------------------------------------------------------------------------------
// Memory and thread placement
// ---------------------------------------------------------------------------------------------

// Keeps page faults out of the measurement.
//
// Learning note: Linux maps memory lazily. A freshly allocated page is only backed by RAM when it
// is first touched, and that first touch costs a page fault of a microsecond or more. The kernel
// may also swap pages out later. mlockall(MCL_CURRENT | MCL_FUTURE) pins all current and future
// pages in RAM, a standard step in real-time applications.
//
// Only attempted when the lock cannot run into RLIMIT_MEMLOCK (root, or an unlimited limit). With a
// finite limit mlockall(MCL_FUTURE) may succeed while the process is still small and then make the
// later shared-memory mappings and thread stacks fail, which is far worse than a few page faults.
inline void LockMemory()
{
    struct rlimit limit
    {
    };
    const bool unlimited = (::getrlimit(RLIMIT_MEMLOCK, &limit) == 0) && (limit.rlim_cur == RLIM_INFINITY);
    if (!unlimited && ::geteuid() != 0)
    {
        std::cerr << "note: memory is not locked (not root and RLIMIT_MEMLOCK is finite). "
                  << "Page faults may show up as latency outliers.\n";
        return;
    }
    if (::mlockall(MCL_CURRENT | MCL_FUTURE) != 0)
    {
        std::cerr << "warning: mlockall() failed (" << std::strerror(errno)
                  << "). Page faults may show up as latency outliers.\n";
    }
}

// The CPU this thread is running on right now. Costs a few nanoseconds: the C library reads it from
// memory the kernel keeps up to date, without a system call.
inline std::uint16_t CurrentCpu() noexcept
{
    return static_cast<std::uint16_t>(::sched_getcpu());
}

// Restricts the calling thread, and the threads it creates later, to one CPU.
inline bool PinThisThread(const int cpu)
{
    cpu_set_t cpus;
    CPU_ZERO(&cpus);
    CPU_SET(static_cast<std::size_t>(cpu), &cpus);
    // Learning note: thread id 0 means "the calling thread", not the whole process.
    if (::sched_setaffinity(0, sizeof(cpus), &cpus) != 0)
    {
        std::cerr << "Unable to pin a thread to CPU " << cpu << ": " << std::strerror(errno) << '\n';
        return false;
    }
    return true;
}

// ---------------------------------------------------------------------------------------------
// Description of the machine
// ---------------------------------------------------------------------------------------------

// First line of a file in /proc or /sys, or "" if there is no such file.
inline std::string ReadFirstLine(const std::string& path)
{
    std::ifstream file{path};
    std::string line{};
    std::getline(file, line);
    return line;
}

// Value of the first "key : value" line in a file such as /proc/cpuinfo or /proc/self/status.
inline std::string ReadField(const std::string& path, const std::string_view key)
{
    std::ifstream file{path};
    std::string line{};
    while (std::getline(file, line))
    {
        const auto colon = line.find(':');
        if (colon == std::string::npos || line.compare(0U, key.size(), key) != 0 ||
            line.find_first_not_of(" \t", key.size()) != colon)
        {
            continue;
        }
        const auto value = line.find_first_not_of(" \t", colon + 1U);
        return (value == std::string::npos) ? std::string{} : line.substr(value);
    }
    return {};
}

// Distinct contents of /sys/devices/system/cpu/cpu<N>/<file> over the CPUs this process may use.
// They normally agree, so the result is one word. "a/b" says that they do not.
inline std::string ReadPerCpu(const std::string& file)
{
    cpu_set_t allowed;
    CPU_ZERO(&allowed);
    if (::sched_getaffinity(0, sizeof(allowed), &allowed) != 0)
    {
        return {};
    }
    std::set<std::string> values{};
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu)
    {
        if (CPU_ISSET(static_cast<std::size_t>(cpu), &allowed))
        {
            const auto value = ReadFirstLine("/sys/devices/system/cpu/cpu" + std::to_string(cpu) + "/" + file);
            if (!value.empty())
            {
                values.insert(value);
            }
        }
    }
    std::string joined{};
    for (const auto& value : values)
    {
        joined += (joined.empty() ? "" : "/") + value;
    }
    return joined;
}

// The name of an ARM CPU. ARM kernels report only who designed it and which type it is, both as numbers. This knows
// Arm's server cores, which GitHub's machines have. The numbers are the ones in the Linux source,
// arch/arm64/include/asm/cputype.h. Anything else is described by its numbers, which a search engine knows.
inline std::string ArmCpuModel(const std::string& implementer, const std::string& part)
{
    struct Core
    {
        const char* part;
        const char* name;
    };
    constexpr std::array<Core, 6U> kServerCores{{{"0xd0c", "Arm Neoverse N1"},
                                                 {"0xd40", "Arm Neoverse V1"},
                                                 {"0xd49", "Arm Neoverse N2"},
                                                 {"0xd4f", "Arm Neoverse V2"},
                                                 {"0xd84", "Arm Neoverse V3"},
                                                 {"0xd8e", "Arm Neoverse N3"}}};
    for (const auto& core : kServerCores)
    {
        if (implementer == "0x41" && part == core.part)
        {
            return core.name;
        }
    }
    return "ARM part " + part + " of implementer " + implementer;
}

// The name of the CPU, followed by the name of the board if the kernel knows it. Boards describe themselves in the
// "device tree" that the boot loader hands to the kernel. PCs and servers have none.
inline std::string CpuModel()
{
    const auto name = ReadField("/proc/cpuinfo", "model name");
    const auto part = ReadField("/proc/cpuinfo", "CPU part");
    if (!name.empty() || part.empty())
    {
        return name;  // x86 kernels report the name themselves
    }
    // The text in the device tree ends with a NUL character, which c_str() cuts off.
    const std::string board{ReadFirstLine("/proc/device-tree/model").c_str()};
    return ArmCpuModel(ReadField("/proc/cpuinfo", "CPU implementer"), part) + (board.empty() ? "" : ", " + board);
}

// The scheduling policy of this process, for example "SCHED_FIFO 99", where 99 is the priority. docs/04 explains what
// it changes.
inline std::string DescribeScheduler()
{
    struct sched_param parameters
    {
    };
    (void)::sched_getparam(0, &parameters);
    std::ostringstream description{};
    switch (::sched_getscheduler(0))
    {
        case SCHED_FIFO:
            description << "SCHED_FIFO " << parameters.sched_priority;
            break;
        case SCHED_RR:
            description << "SCHED_RR " << parameters.sched_priority;
            break;
        case SCHED_OTHER:
            description << "SCHED_OTHER";
            break;
        default:
            description << "other";
            break;
    }
    return description.str();
}

// Adds what a latency depends on besides the code to the "context" block of the result file. A
// number without it cannot be compared with another one, and filling it in by hand from memory is
// how mistakes get into a results log.
//
// Call it after LockMemory(). The versions of S-CORE are not known here: run_benchmark.sh reads them
// from MODULE.bazel and passes them with --benchmark_context.
inline void AddEnvironmentContext()
{
    const auto add = [](const char* const key, const std::string& value) {
        benchmark::AddCustomContext(key, value.empty() ? "unknown" : value);
    };
    // For kernel files that are missing or empty when the feature is off.
    const auto add_or_none = [](const char* const key, const std::string& value) {
        benchmark::AddCustomContext(key, (value.empty() || value == "(null)") ? "none" : value);
    };

    struct utsname kernel
    {
    };
    (void)::uname(&kernel);
    add("kernel", kernel.release);
    add("preempt_rt", std::string_view{kernel.version}.find("PREEMPT_RT") != std::string_view::npos ? "yes" : "no");
    add("cpu_model", CpuModel());

    add("cpus_allowed", ReadField("/proc/self/status", "Cpus_allowed_list"));
    add_or_none("cpus_isolated", ReadFirstLine("/sys/devices/system/cpu/isolated"));
    add_or_none("cpus_nohz_full", ReadFirstLine("/sys/devices/system/cpu/nohz_full"));
    add_or_none("governor", ReadPerCpu("cpufreq/scaling_governor"));
    add_or_none("energy_preference", ReadPerCpu("cpufreq/energy_performance_preference"));

    add("scheduler", DescribeScheduler());
    add("memory_locked", ReadField("/proc/self/status", "VmLck") == "0 kB" ? "no" : "yes");
    // Timestamps of two CPUs are subtracted from each other, so the clock behind them matters: "tsc"
    // is fast and the kernel has checked that it is synchronised across CPUs.
    add("clocksource", ReadFirstLine("/sys/devices/system/clocksource/clocksource0/current_clocksource"));
#if defined(__clang__)
    add("compiler", "Clang " __clang_version__);
#else
    add("compiler", "GCC " __VERSION__);
#endif
}

}  // namespace pingpong

#endif  // SRC_BENCHMARK_LINUX_ENVIRONMENT_H
