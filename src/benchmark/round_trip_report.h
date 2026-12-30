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

// Collects round trips and turns them into Google Benchmark counters. Both benchmarks in this package
// report through this file, so that their results have the same names and the same meaning:
//
//        Master                                   Reflector
//          |  t0  just before Send(ping)              |
//          |------------------ ping ----------------->|  t1  ping in the Reflector's hands
//          |                                          |      turnaround: allocate, write, copy
//          |<----------------- pong ------------------|  t2  just before Send(pong)
//     t3   |  pong in the Master's hands              |
//
//   ping = t1 - t0     turnaround = t2 - t1     pong = t3 - t2     round trip = t3 - t0
//
// Learning note: t1 and t2 are read by the Reflector, t0 and t3 by the Master, possibly in another
// process and on another CPU. Subtracting them is allowed because std::chrono::steady_clock is
// CLOCK_MONOTONIC, which is one clock for the whole machine. It would be wrong between two machines, or
// between two containers with their own time namespace.

#ifndef SRC_BENCHMARK_ROUND_TRIP_REPORT_H
#define SRC_BENCHMARK_ROUND_TRIP_REPORT_H

#include "src/benchmark/latency_stats.h"

#include <benchmark/benchmark.h>

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <set>
#include <string>
#include <vector>

namespace pingpong
{

// steady_clock is CLOCK_MONOTONIC on Linux. high_resolution_clock is deliberately not used: in
// libstdc++ it aliases system_clock, which can jump under NTP corrections.
using Clock = std::chrono::steady_clock;
// Learning note: steady_clock::now() costs about 20 ns on x86-64 Linux, because it reads the TSC
// through the vDSO without a system call. That is small next to a ~10 µs round trip. In a polling run,
// where a round trip takes about a microsecond or less, the clock reads are a visible part of it.

// A time_point of steady_clock as a plain number and back, to carry it through shared memory. How a
// time_point is laid out is up to the library; nanoseconds since the clock's epoch are not.
inline std::int64_t ToNanoseconds(const Clock::time_point time) noexcept
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count();
}

inline Clock::time_point FromNanoseconds(const std::int64_t nanoseconds) noexcept
{
    return Clock::time_point{std::chrono::nanoseconds{nanoseconds}};
}

// A duration of less than 4.2 s, the most that fits into 32 bits. The longest timeout is 2 s.
inline std::uint32_t Nanoseconds(const Clock::duration duration) noexcept
{
    return static_cast<std::uint32_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(duration).count());
}

// The four timestamps of a round trip, see the diagram above.
struct RoundTripTimestamps
{
    Clock::time_point ping_sent{};
    Clock::time_point ping_received{};
    Clock::time_point pong_sent{};
    Clock::time_point pong_received{};

    // A message cannot arrive before it was sent. If it seems to, the two processes do not read the same
    // clock and the length of each leg is meaningless.
    bool InOrder() const noexcept
    {
        return ping_sent <= ping_received && ping_received <= pong_sent && pong_sent <= pong_received;
    }
};

// One measured round trip, durations in nanoseconds. A polling run records millions of these, so the
// struct is kept small.
struct RoundTripRecord
{
    std::uint32_t round_trip{0U};
    std::uint32_t send_call{0U};  // how long Send(ping) kept the caller busy
    std::uint32_t ping{0U};
    std::uint32_t turnaround{0U};
    std::uint32_t pong{0U};
    std::uint16_t sender_cpu{0U};     // the benchmark thread, just before Send(ping)
    std::uint16_t reflector_cpu{0U};  // the thread that received the ping
    std::uint16_t receiver_cpu{0U};   // the thread that received the pong

    // Precondition: times.InOrder().
    void SetDurations(const RoundTripTimestamps& times, const Clock::time_point send_returned) noexcept
    {
        round_trip = Nanoseconds(times.pong_received - times.ping_sent);
        send_call = Nanoseconds(send_returned - times.ping_sent);
        ping = Nanoseconds(times.ping_received - times.ping_sent);
        turnaround = Nanoseconds(times.pong_sent - times.ping_received);
        pong = Nanoseconds(times.pong_received - times.pong_sent);
    }
};

// Keeps every round trip of one run and calculates the counters afterwards. Doing the calculation during the run
// would disturb what is being measured.
class RoundTripRecorder final
{
  public:
    // More than this is refused: it would take over a gigabyte of locked memory.
    static constexpr benchmark::IterationCount kMaxRoundTrips{40'000'000};

    // The memory for every record is allocated and touched up front, so that recording one never
    // allocates and never causes a page fault inside the measured loop.
    explicit RoundTripRecorder(const benchmark::IterationCount round_trips)
        : records_(static_cast<std::size_t>(round_trips))
    {
    }

    void Add(const RoundTripRecord& record) noexcept
    {
        records_[size_] = record;
        ++size_;
    }

    // Sets the counters described in docs/running.md. `wall_elapsed` is the duration of the whole loop,
    // including what lies outside the timed region.
    void Report(benchmark::State& state, const std::size_t payload_bytes, const Clock::duration wall_elapsed)
    {
        records_.resize(size_);
        if (records_.empty())
        {
            return;
        }

        state.counters["payload_bytes"] = static_cast<double>(payload_bytes);
        state.counters["samples"] = static_cast<double>(size_);

        const auto round_trip = Summary(&RoundTripRecord::round_trip);
        state.counters["rtt_min_ns"] = round_trip.min;
        state.counters["rtt_mean_ns"] = round_trip.mean;
        state.counters["rtt_stddev_ns"] = round_trip.stddev;
        SetPercentiles(state, "rtt", round_trip);
        SetPercentiles(state, "ping", Summary(&RoundTripRecord::ping));
        SetPercentiles(state, "turnaround", Summary(&RoundTripRecord::turnaround));
        SetPercentiles(state, "pong", Summary(&RoundTripRecord::pong));
        SetPercentiles(state, "send_call", Summary(&RoundTripRecord::send_call));

        // Closed-loop rate including everything outside the timed region (payload fill, wake-up).
        state.counters["wall_round_trips_per_sec"] =
            static_cast<double>(size_) / std::chrono::duration<double>(wall_elapsed).count();

        ReportPlacement(state);
    }

  private:
    // Statistics of one field over all records. `&RoundTripRecord::ping` says which field.
    LatencyStats Summary(std::uint32_t RoundTripRecord::*const field) const
    {
        std::vector<double> values{};
        values.reserve(records_.size());
        for (const auto& record : records_)
        {
            values.push_back(static_cast<double>(record.*field));
        }
        return Summarise(values);
    }

    // A percentile without enough samples is left out instead of being reported anyway.
    static void SetPercentiles(benchmark::State& state, const std::string& name, const LatencyStats& stats)
    {
        const auto set = [&state, &name](const char* const suffix, const std::optional<double>& value) {
            if (value.has_value())
            {
                state.counters[name + suffix] = *value;
            }
        };
        set("_p50_ns", stats.p50);
        set("_p99_ns", stats.p99);
        set("_p999_ns", stats.p999);
        state.counters[name + "_max_ns"] = stats.max;
    }

    // Says where the threads really ran. A pinned process may still put its sender and its receiver on
    // the same CPU, and then the result is the cost of a context switch, not of a message between two
    // cores. docs/04 explains when that happens.
    void ReportPlacement(benchmark::State& state) const
    {
        std::set<std::uint16_t> senders{};
        std::set<std::uint16_t> reflectors{};
        std::set<std::uint16_t> receivers{};
        std::size_t ping_crossed{0U};
        std::size_t pong_crossed{0U};
        for (const auto& record : records_)
        {
            senders.insert(record.sender_cpu);
            reflectors.insert(record.reflector_cpu);
            receivers.insert(record.receiver_cpu);
            ping_crossed += (record.sender_cpu != record.reflector_cpu) ? 1U : 0U;
            pong_crossed += (record.reflector_cpu != record.receiver_cpu) ? 1U : 0U;
        }
        const auto count = static_cast<double>(records_.size());
        state.counters["ping_cross_cpu_pct"] = 100.0 * static_cast<double>(ping_crossed) / count;
        state.counters["pong_cross_cpu_pct"] = 100.0 * static_cast<double>(pong_crossed) / count;
        state.SetLabel("cpus " + Join(senders) + " > " + Join(reflectors) + " > " + Join(receivers));
    }

    // {2, 3} becomes "2,3".
    static std::string Join(const std::set<std::uint16_t>& cpus)
    {
        std::string joined{};
        for (const auto cpu : cpus)
        {
            joined += (joined.empty() ? "" : ",") + std::to_string(cpu);
        }
        return joined;
    }

    std::vector<RoundTripRecord> records_;  // room for the whole run from the start
    std::size_t size_{0U};                  // how many of them are in use
};

}  // namespace pingpong

#endif  // SRC_BENCHMARK_ROUND_TRIP_REPORT_H
