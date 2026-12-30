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

// Summary statistics over latency samples. No dependency on mw::com or Google Benchmark, so that
// latency_stats_test.cpp can check it on its own.

#ifndef SRC_BENCHMARK_LATENCY_STATS_H
#define SRC_BENCHMARK_LATENCY_STATS_H

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <numeric>
#include <optional>
#include <vector>

namespace pingpong
{

// How many samples must lie beyond a percentile before it is reported.
//
// Learning note: a percentile is an estimate, and its quality depends on how many samples lie
// beyond it. Out of 640 samples, 0.64 lie beyond the p99.9: the "p99.9" is then simply the largest
// sample under another name, and one unlucky interrupt decides it. Ten samples beyond is a common
// rule of thumb. It asks for 1 000 samples for a p99 and 10 000 for a p99.9.
constexpr std::size_t kMinSamplesBeyondPercentile{10U};

// What Summarise() returns. The values have the unit of the samples, here nanoseconds.
struct LatencyStats
{
    std::size_t samples{0U};
    double min{0.0};
    double mean{0.0};
    double max{0.0};
    double stddev{0.0};
    // Empty when there are too few samples to support the percentile.
    std::optional<double> p50{};
    std::optional<double> p99{};
    std::optional<double> p999{};
};

// Nearest-rank percentile, given in thousandths (999 is the p99.9). Integer arithmetic, because
// 0.999 has no exact binary representation and a rounding error could pick the neighbouring rank.
// Reorders `samples`.
inline std::optional<double> Percentile(std::vector<double>& samples, const std::size_t per_mille)
{
    const auto count = samples.size();
    if (count * (1000U - per_mille) < kMinSamplesBeyondPercentile * 1000U)
    {
        return std::nullopt;
    }
    const auto rank = ((count * per_mille) + 999U) / 1000U;  // 1-based, rounded up
    const auto position = samples.begin() + static_cast<std::vector<double>::difference_type>(rank - 1U);
    // Learning note: nth_element() puts the right value at `position` without sorting the rest. That
    // is O(n) instead of O(n log n), which matters for the millions of samples of a polling run.
    std::nth_element(samples.begin(), position, samples.end());
    return *position;
}

// Learning note: why percentiles and not just the mean? Latency distributions are not
// symmetric: most samples sit near the minimum and a few are much slower (a page fault, an
// interrupt, a preemption). The mean hides those outliers; p99 and p99.9 show them. Real-time
// systems are judged by the worst case, so max and p99.9 matter more than the average.
// p50 (the median) is the "typical" value and is robust against outliers.
//
// The standard deviation is the population form (divide by N), which is fine for the thousands of
// samples a run collects.
//
// Reorders `samples`.
inline LatencyStats Summarise(std::vector<double>& samples)
{
    LatencyStats stats{};
    stats.samples = samples.size();
    if (samples.empty())
    {
        return stats;
    }

    const auto count = static_cast<double>(samples.size());
    const auto extremes = std::minmax_element(samples.cbegin(), samples.cend());
    stats.min = *extremes.first;
    stats.max = *extremes.second;
    stats.mean = std::accumulate(samples.cbegin(), samples.cend(), 0.0) / count;
    const auto squared_deviations =
        std::accumulate(samples.cbegin(), samples.cend(), 0.0, [mean = stats.mean](const double sum, const double v) {
            return sum + ((v - mean) * (v - mean));
        });
    stats.stddev = std::sqrt(squared_deviations / count);

    stats.p50 = Percentile(samples, 500U);
    stats.p99 = Percentile(samples, 990U);
    stats.p999 = Percentile(samples, 999U);
    return stats;
}

}  // namespace pingpong

#endif  // SRC_BENCHMARK_LATENCY_STATS_H
