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

// The command-line flags that the two benchmarks in this package have in common.

#ifndef SRC_BENCHMARK_COMMAND_LINE_H
#define SRC_BENCHMARK_COMMAND_LINE_H

#include <sched.h>

#include <charconv>
#include <optional>
#include <string_view>
#include <system_error>

namespace pingpong
{

// How a side learns that a message has arrived.
enum class Reception
{
    kHandler,  // it sleeps and is woken up: a notification through the kernel
    kPolling,  // it keeps looking: no system call, but it occupies a CPU all the time
};

// Which CPU each side is pinned to, from --cores=<master>,<reflector>.
struct CorePair
{
    int master{0};
    int reflector{0};
};

// "value" if `argument` is "<flag>=value", nothing otherwise.
inline std::optional<std::string_view> FlagValue(const std::string_view argument, const std::string_view flag)
{
    if (argument.size() <= flag.size() || argument.substr(0U, flag.size()) != flag || argument[flag.size()] != '=')
    {
        return std::nullopt;
    }
    return argument.substr(flag.size() + 1U);
}

// A number of zero or more. Nothing if the text is anything else.
//
// Learning note: std::from_chars() reports garbage ("3x") and overflow as errors. atoi() would quietly
// return a number.
inline std::optional<int> ParseNumber(const std::string_view text)
{
    int number{0};
    const auto* const end = text.data() + text.size();
    const auto parsed = std::from_chars(text.data(), end, number);
    if (parsed.ec != std::errc{} || parsed.ptr != end || number < 0)
    {
        return std::nullopt;
    }
    return number;
}

// Nothing if the text is neither "handler" nor "polling".
inline std::optional<Reception> ParseReception(const std::string_view text)
{
    if (text == "handler")
    {
        return Reception::kHandler;
    }
    if (text == "polling")
    {
        return Reception::kPolling;
    }
    return std::nullopt;
}

// "2,3" becomes {2, 3}. Nothing if these are not two different numbers that a CPU can have.
inline std::optional<CorePair> ParseCores(const std::string_view text)
{
    const auto comma = text.find(',');
    if (comma == std::string_view::npos)
    {
        return std::nullopt;
    }
    const auto master = ParseNumber(text.substr(0U, comma));
    const auto reflector = ParseNumber(text.substr(comma + 1U));
    // Two spinning threads on one CPU would take turns in time slices of milliseconds.
    if (!master.has_value() || !reflector.has_value() || *master == *reflector || *master >= CPU_SETSIZE ||
        *reflector >= CPU_SETSIZE)
    {
        return std::nullopt;
    }
    return CorePair{*master, *reflector};
}

// The opposite of ParseReception(), for the result file.
inline const char* Name(const Reception reception) noexcept
{
    return (reception == Reception::kPolling) ? "polling" : "handler";
}

}  // namespace pingpong

#endif  // SRC_BENCHMARK_COMMAND_LINE_H
