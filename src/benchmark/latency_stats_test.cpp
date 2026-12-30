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

// Checks latency_stats.h on inputs whose answers are known by hand. A plain main() instead of a test
// framework, so that the package needs no further dependency. assert() would not do: -c opt defines
// NDEBUG, which removes it.
//
//   bazel test --config=host //src/benchmark:latency_stats_test

#include "src/benchmark/latency_stats.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <iostream>
#include <numeric>
#include <random>
#include <string_view>
#include <vector>

namespace
{

int g_failures{0};

// Reports a wrong result and goes on, so that one run shows all of them.
void Check(const bool condition, const std::string_view what)
{
    if (!condition)
    {
        std::cerr << "FAILED: " << what << '\n';
        ++g_failures;
    }
}

// 1, 2, ..., count in random order. The nearest-rank percentile of these is the rank itself.
std::vector<double> ShuffledRanks(const std::size_t count)
{
    std::vector<double> samples(count);
    std::iota(samples.begin(), samples.end(), 1.0);
    std::mt19937 generator{42U};
    std::shuffle(samples.begin(), samples.end(), generator);
    return samples;
}

// All values of a distribution that can be calculated by hand.
void TestKnownDistribution()
{
    auto samples = ShuffledRanks(10000U);
    const auto stats = pingpong::Summarise(samples);
    Check(stats.samples == 10000U, "sample count");
    Check(stats.min == 1.0, "min");
    Check(stats.max == 10000.0, "max");
    Check(stats.mean == 5000.5, "mean");
    Check(stats.p50 == 5000.0, "p50 is rank 5000");
    Check(stats.p99 == 9900.0, "p99 is rank 9900");
    Check(stats.p999 == 9990.0, "p99.9 is rank 9990");
    // Population standard deviation of 1..n is sqrt((n^2 - 1) / 12).
    Check(std::abs(stats.stddev - std::sqrt((1.0e8 - 1.0) / 12.0)) < 1.0e-6, "stddev");
}

// 10 001 samples: the ranks are not whole numbers, and "nearest rank" means the next one up.
void TestRankIsRoundedUp()
{
    auto samples = ShuffledRanks(10001U);
    const auto stats = pingpong::Summarise(samples);
    Check(stats.p50 == 5001.0, "p50 of 10001 samples is rank 5001");
    Check(stats.p99 == 9901.0, "p99 of 10001 samples is rank 9901");
    Check(stats.p999 == 9991.0, "p99.9 of 10001 samples is rank 9991");
}

// The limits of kMinSamplesBeyondPercentile, one sample below and exactly at each of them.
void TestPercentilesNeedEnoughSamples()
{
    auto nineteen = ShuffledRanks(19U);
    Check(!pingpong::Summarise(nineteen).p50.has_value(), "19 samples do not support a p50");
    auto twenty = ShuffledRanks(20U);
    Check(pingpong::Summarise(twenty).p50 == 10.0, "20 samples support a p50");

    auto below_p99 = ShuffledRanks(999U);
    Check(!pingpong::Summarise(below_p99).p99.has_value(), "999 samples do not support a p99");
    auto enough_p99 = ShuffledRanks(1000U);
    const auto stats = pingpong::Summarise(enough_p99);
    Check(stats.p99 == 990.0, "1000 samples support a p99");
    Check(!stats.p999.has_value(), "1000 samples do not support a p99.9");

    auto below_p999 = ShuffledRanks(9999U);
    Check(!pingpong::Summarise(below_p999).p999.has_value(), "9999 samples do not support a p99.9");
}

// Nothing to calculate with. It must not crash or divide by zero.
void TestDegenerateInputs()
{
    std::vector<double> none{};
    Check(pingpong::Summarise(none).samples == 0U, "no samples");

    std::vector<double> one{7.0};
    const auto stats = pingpong::Summarise(one);
    Check(stats.min == 7.0 && stats.max == 7.0 && stats.mean == 7.0 && stats.stddev == 0.0, "one sample");
}

}  // namespace

int main()
{
    TestKnownDistribution();
    TestRankIsRoundedUp();
    TestPercentilesNeedEnoughSamples();
    TestDegenerateInputs();
    if (g_failures != 0)
    {
        std::cerr << g_failures << " check(s) failed\n";
        return EXIT_FAILURE;
    }
    std::cout << "all checks passed\n";
    return EXIT_SUCCESS;
}
