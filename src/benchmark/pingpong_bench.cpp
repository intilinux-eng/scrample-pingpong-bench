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

// Ping-pong latency / jitter / throughput benchmark for score::mw::com (LoLa shared-memory binding).
//
//      Master  -- ping on Topic_A -->  Reflector
//      Master <-- pong on Topic_B --   Reflector
//
// Both sides can live in one process (--role=both, the default) or in two (--role=master /
// --role=reflector), which is the configuration that actually crosses a process boundary.
//
// How a side learns that a message has arrived is a second choice, --reception=:
//
//   handler  (default) mw::com calls a receive handler. The Master runs on the Google Benchmark thread;
//            the Reflector has no thread of its own, it runs entirely inside the handler, on a thread
//            of mw::com. A side that sleeps has to be woken up through the kernel.
//   polling  both sides call GetNewSamples() in a loop. No system call is left on the path, but each
//            side keeps a CPU busy all the time.
//
// A third choice is the number of additional subscribers of Topic_A that receive every ping and
// answer nothing: --listeners=N inside the Reflector's process, or --role=listener for each one in a
// process of its own. It shows what fan-out costs the sender and the last subscriber in line.
//
// Three benchmarks are registered, because "echo the same data back" and "O(1)" cannot both hold:
// mw::com cannot re-publish a received sample on another event, so echoing the bytes costs a memcpy.
//
//   BM_PingPong           Timed region: Send(ping) -> pong received. The Master writes N payload
//                         bytes before the timed region, the Reflector echoes the header only.
//                         This is the transfer as an application sees it right after producing data.
//   BM_PingPong_NoFill    Same, but the payload bytes are not written at all. Writing megabytes
//                         evicts the CPU caches, which slows down whatever runs next. This variant
//                         removes that side effect and shows the transfer on its own.
//   BM_PingPong_FullEcho  Timed region: Allocate + fill N bytes + Send -> pong received. The
//                         Reflector memcpy()s all N bytes into its pong. This is the literal
//                         "exact same data back" flow and is O(N) by construction - the linear part
//                         is application memory bandwidth, not the middleware.
//
// The Reflector writes its own timestamps into the pong, so every round trip is also split into its
// legs: ping, the Reflector's turnaround, pong. round_trip_report.h has the diagram.
// ipc_baseline_bench.cpp runs the same exchange without mw::com, to show how much of it is the kernel.
//
// API usage follows score_communication v0.7.0 (S-CORE platform release v1.0.0).
//
// ---------------------------------------------------------------------------------------------
// How to read this file (learning guide)
// ---------------------------------------------------------------------------------------------
// Comments that start with "Learning note" explain *why* a language feature or system call is
// used, for readers who are new to C++, IPC or benchmarking. The other comments document the
// design. Suggested reading order:
//
//   1. PingPongPayload       what travels through shared memory, and why its type is so strict
//   2. Topic*Interface       how mw::com turns one C++ class into a sender and a receiver side
//   3. Reflector             the side that answers: subscribe, receive, allocate, send
//   4. Master::RoundTrip     the measured exchange: where the clock starts and stops
//   5. Master::OnPong        how a result crosses from an mw::com thread to the benchmark thread
//   6. RunPingPong           how Google Benchmark is told what to measure
//   7. main()                start-up order, real-time preparations, shutdown
//   8. latency_stats.h       percentiles, and when a sample is too small to have one
//
// Vocabulary used throughout:
//   Skeleton  the providing side of a service (it "offers" and sends events). ara::com term.
//   Proxy     the consuming side (it "finds" the service and subscribes to events).
//   Event     a typed, one-way data channel of a service: here "ping" and "pong".
//   Sample    one value sent on an event. In LoLa it is a slot in a shared-memory pool.
//   Leg       one direction of the exchange: the ping leg or the pong leg.
//   RTT       round-trip time: ping out and pong back.

// Learning note: the headers below fall into four groups.
//   - src/benchmark: statistics, machine description and flags, shared with ipc_baseline_bench.cpp.
//   - Google Benchmark: the measurement harness (iterations, statistics, JSON/CSV output).
//   - score/mw/com: the middleware under test.
//   - The C++ standard library for everything else, plus one POSIX header, <semaphore.h>. <atomic>,
//     <mutex> and <condition_variable> are the thread-synchronisation tools; <chrono> is the clock.

#include "src/benchmark/command_line.h"
#include "src/benchmark/linux_environment.h"
#include "src/benchmark/round_trip_report.h"

#include <benchmark/benchmark.h>

#include "score/mw/com/runtime.h"
#include "score/mw/com/types.h"

#include <score/assert.hpp>

#include <semaphore.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <csignal>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

// Learning note: an unnamed namespace gives everything inside it internal linkage, the modern
// replacement for marking each function `static`. Nothing here can clash with a symbol of the
// same name in the S-CORE libraries, and the compiler knows the code is used only in this file.
namespace
{

using pingpong::Clock;
using pingpong::FromNanoseconds;
using pingpong::Reception;
using pingpong::ToNanoseconds;

// Learning note: this enables the literals 30s, 50ms, 2s used below. They produce typed
// std::chrono durations, so the unit is part of the type and "2" can never be misread as
// milliseconds when seconds were meant.
using namespace std::chrono_literals;

// Learning note: `constexpr` values are known at compile time. kMaxPayloadBytes in particular has
// to be, because it sizes the std::array inside the payload type, and a type's size is fixed
// when the program is compiled. The `{}` braces (list initialisation) reject narrowing
// conversions, and the U suffix keeps the arithmetic unsigned. 10U << 20U is 10 * 2^20 = 10 MiB.
constexpr std::size_t kMinPayloadBytes{64U};
constexpr std::size_t kMaxPayloadBytes{10U << 20U};

// Samples a subscriber may hold at once. Must stay below numberOfSampleSlots in mw_com_config.json.
//
// Learning note: the shared-memory pool of each event has a fixed number of slots (5 in the
// manifest). Every slot is either being written by the sender, published, or held by a reader.
// If readers could hold all of them, the sender's Allocate() would find no free slot and fail.
// Keeping the per-subscriber limit (2) below the pool size leaves the sender room to work.
constexpr std::size_t kMaxSamplesPerSubscription{2U};

// Limits for additional subscribers. LoLa calls at most 5 receive handlers per event in one process
// (kMaxReceiveHandlersPerEvent in message_passing_service_instance.h) and only logs an error for the
// rest. The Reflector needs one of the five.
constexpr int kMaxListenersInProcess{4};
constexpr std::size_t kMaxSamplesPerListener{1U};

constexpr auto kDiscoveryTimeout{30s};
constexpr auto kDiscoveryPollInterval{50ms};
constexpr auto kHandshakeAttemptTimeout{250ms};
constexpr auto kRoundTripTimeout{2s};

// Must match "instanceSpecifier" in etc/mw_com_config.json.
constexpr std::string_view kTopicASpecifier{"score/benchmark/topic_a"};
constexpr std::string_view kTopicBSpecifier{"score/benchmark/topic_b"};

// ---------------------------------------------------------------------------------------------
// Payload
// ---------------------------------------------------------------------------------------------

enum class EchoMode : std::uint32_t
{
    kHeaderOnly = 0U,
    kFullPayload = 1U,
};

// mw::com event types are fixed at compile time and live directly in shared memory, so a payload
// cannot be resized per iteration. The slot is therefore sized for the largest payload and
// `payload_size` says how many bytes of `data` an iteration uses. The middleware transfers the slot
// by reference whatever its size, which is exactly the property under test.
//
// At ~10 MiB this type must never be placed on the stack. It only ever exists inside slots handed
// out by SkeletonEvent::Allocate().
struct PingPongPayload
{
    std::uint64_t sequence_id;
    std::uint64_t payload_size;
    // Set by the Reflector in a pong, zero in a ping. Nanoseconds of steady_clock.
    std::int64_t ping_received_ns;
    std::int64_t pong_sent_ns;
    EchoMode echo_mode;
    std::uint32_t reflector_cpu;
    std::array<std::uint8_t, kMaxPayloadBytes> data;
};

// Learning note: why std::array and not std::vector or std::string? A std::vector stores a
// pointer to heap memory owned by the process that created it. Another process maps the shared
// memory at a different address and has no access to that heap, so the pointer would be
// meaningless or dangerous there. std::array keeps its bytes inline, inside the struct, so the
// whole payload is one contiguous block that is valid wherever it is mapped.
//
// The two static_asserts turn that rule into a compile error instead of a runtime crash:
//   - trivially copyable: no user-written copy/move/destructor logic, so the object can be
//     treated as raw bytes (what memcpy and shared memory do);
//   - standard layout: the member order and padding follow fixed rules, so two processes
//     compiled from this file agree on where every field lives.
// The fields are also ordered from largest to smallest alignment (8, 8, 8, 8, 4, 4, then bytes),
// which avoids hidden padding between them.
static_assert(std::is_trivially_copyable_v<PingPongPayload>, "payload is shared between processes as raw memory");
static_assert(std::is_standard_layout_v<PingPongPayload>, "payload layout must be identical in both processes");

// ---------------------------------------------------------------------------------------------
// Service interfaces (mw::com's code-first equivalent of an ara::com IDL)
// ---------------------------------------------------------------------------------------------
//
// Learning note: the "trait" pattern. Each interface is written once, as a class template over a
// `Trait`. mw::com supplies two traits:
//   - AsSkeleton<...> instantiates it with SkeletonTrait: Event<T> becomes a SkeletonEvent<T>,
//     which has Allocate() and Send();
//   - AsProxy<...> instantiates it with ProxyTrait: Event<T> becomes a ProxyEvent<T>, which has
//     Subscribe(), SetReceiveHandler() and GetNewSamples().
// So the sender and the receiver are generated from one definition and cannot disagree on the
// event names or types. In ara::com the same thing is generated from an ARXML/IDL file instead.
//
// `typename` and `template` in `typename Trait::template Event<...>` are required by C++ because
// `Trait` is a template parameter: without them the compiler cannot know that Event is a type
// template rather than a value. `using Trait::Base::Base;` inherits the base class constructors.
// The string "ping" must match "eventName" in etc/mw_com_config.json.

template <typename Trait>
class TopicAInterface : public Trait::Base
{
  public:
    using Trait::Base::Base;

    typename Trait::template Event<PingPongPayload> ping_{*this, "ping"};
};

template <typename Trait>
class TopicBInterface : public Trait::Base
{
  public:
    using Trait::Base::Base;

    typename Trait::template Event<PingPongPayload> pong_{*this, "pong"};
};

using TopicASkeleton = score::mw::com::AsSkeleton<TopicAInterface>;
using TopicAProxy = score::mw::com::AsProxy<TopicAInterface>;
using TopicBSkeleton = score::mw::com::AsSkeleton<TopicBInterface>;
using TopicBProxy = score::mw::com::AsProxy<TopicBInterface>;

// ---------------------------------------------------------------------------------------------
// Process-wide state
// ---------------------------------------------------------------------------------------------

// Learning note: a signal handler may interrupt the program between any two instructions, so it
// is allowed to do very little. Locking a mutex or printing from it can deadlock. Writing a
// lock-free std::atomic is one of the few safe actions, so the handler only sets a flag and the
// loops below check it. memory_order_relaxed is enough because the flag carries no other data
// that would need to become visible together with it.
std::atomic<bool> g_stop_requested{false};    // set by Ctrl+C or `kill`, ends every loop
std::atomic<bool> g_benchmark_failed{false};  // makes the program return an error at the end
sem_t g_stop_semaphore{};                     // wakes up WaitForStop()

void HandleSignal(int /*signal*/)
{
    g_stop_requested.store(true, std::memory_order_relaxed);
    (void)::sem_post(&g_stop_semaphore);
}

bool StopRequested() noexcept
{
    return g_stop_requested.load(std::memory_order_relaxed);
}

// Sleeps until SIGINT or SIGTERM arrives.
//
// Learning note: a loop of "check the flag, sleep 100 ms" would do the same job, but it wakes up ten
// times per second on the very CPU that is being measured, and each time it can delay a message.
// sem_post() is on the short list of functions that a signal handler may call.
void WaitForStop() noexcept
{
    while (!StopRequested())
    {
        (void)::sem_wait(&g_stop_semaphore);
    }
}

// S-CORE checks itself with assertions. When one fails, the program ends, by default without a word. This prints
// which one it was. The program still ends right after.
void ReportFailedAssertion(const score::cpp::handler_parameters& assertion)
{
    std::cerr << "S-CORE assertion failed: " << assertion.condition;
    if (assertion.message != nullptr)
    {
        std::cerr << " (" << assertion.message << ')';
    }
    std::cerr << "\n  in " << assertion.function << ", " << assertion.file << ':' << assertion.line << std::endl;
}

// ---------------------------------------------------------------------------------------------
// mw::com helpers
// ---------------------------------------------------------------------------------------------
//
// Learning note: error handling without exceptions. mw::com functions return a score::Result<T>
// (similar to C++23 std::expected): it holds either a value or an error code, checked with
// has_value() and read with value() or error(). Safety-related automotive code usually avoids
// exceptions because their cost and control flow are hard to bound and to certify, so every
// failure path here is an explicit `if`.
//
// Learning note: an "instance specifier" is a logical name ("score/benchmark/topic_a"). The
// manifest (mw_com_config.json) maps it to a concrete service type, instance id and binding (SHM).
// The code never names shared-memory files or ids, so deployment can change without recompiling.
//
// Since score_communication v0.7.0, InstanceSpecifier::Create() only accepts a std::string rvalue,
// so the string_view is turned into a temporary std::string first.

// Creates the sending side of a topic and announces it. If that fails, it prints the reason and returns nullptr.
template <typename SkeletonType>
std::unique_ptr<SkeletonType> CreateAndOffer(const std::string_view specifier_name)
{
    auto specifier = score::mw::com::InstanceSpecifier::Create(std::string{specifier_name});
    if (!specifier.has_value())
    {
        std::cerr << "Invalid instance specifier '" << specifier_name << "'\n";
        return nullptr;
    }

    auto created = SkeletonType::Create(specifier.value());
    if (!created.has_value())
    {
        std::cerr << "Unable to create skeleton '" << specifier_name << "': " << created.error() << '\n';
        return nullptr;
    }

    // Learning note: `std::move(created).value()` moves the skeleton out of the Result instead of
    // copying it. Skeletons own shared-memory resources and cannot be copied. The unique_ptr lets
    // the owner create the skeleton later than its own constructor (in Offer()), use nullptr for
    // "not created", and destroy it at a well-defined moment.
    auto skeleton = std::make_unique<SkeletonType>(std::move(created).value());
    // OfferService() creates the shared-memory pools and announces the service so that proxies,
    // in this process or another one, can find it.
    const auto offered = skeleton->OfferService();
    if (!offered.has_value())
    {
        std::cerr << "Unable to offer '" << specifier_name << "': " << offered.error() << '\n';
        return nullptr;
    }
    return skeleton;
}

// Creates the receiving side of a topic. The other side may still be starting, so this asks again and again until
// the topic is there, a signal arrives or kDiscoveryTimeout is over. If it fails, it prints the reason and returns
// nullptr.
template <typename ProxyType>
std::unique_ptr<ProxyType> FindAndCreate(const std::string_view specifier_name)
{
    auto specifier = score::mw::com::InstanceSpecifier::Create(std::string{specifier_name});
    if (!specifier.has_value())
    {
        std::cerr << "Invalid instance specifier '" << specifier_name << "'\n";
        return nullptr;
    }

    const auto deadline = Clock::now() + kDiscoveryTimeout;
    while (!StopRequested() && Clock::now() < deadline)
    {
        auto handles = ProxyType::FindService(specifier.value());
        if (handles.has_value() && !handles.value().empty())
        {
            auto created = ProxyType::Create(handles.value().front());
            if (!created.has_value())
            {
                std::cerr << "Unable to create proxy '" << specifier_name << "': " << created.error() << '\n';
                return nullptr;
            }
            return std::make_unique<ProxyType>(std::move(created).value());
        }
        std::this_thread::sleep_for(kDiscoveryPollInterval);
    }

    std::cerr << "Service '" << specifier_name << "' was not found. Is the peer process running?\n";
    return nullptr;
}

// ---------------------------------------------------------------------------------------------
// Reflector: subscribes to Topic_A and answers every ping with a pong on Topic_B.
// ---------------------------------------------------------------------------------------------

// Learning note: `final` forbids deriving from the class. Copy and move are deleted because the
// receive handler captures `this`: if the object could be copied or moved, mw::com would still
// call the handler with the old address. Deleting them makes that mistake impossible to compile.
// This is the "rule of five": once one of the special members matters, decide all five.
class Reflector final
{
  public:
    Reflector() = default;
    Reflector(const Reflector&) = delete;
    Reflector& operator=(const Reflector&) = delete;
    Reflector(Reflector&&) = delete;
    Reflector& operator=(Reflector&&) = delete;

    // In this order: no more notifications, no more pings, and only then no more Topic_B.
    ~Reflector()
    {
        if (ping_proxy_ != nullptr)
        {
            (void)ping_proxy_->ping_.UnsetReceiveHandler();
            ping_proxy_->ping_.Unsubscribe();
        }
        if (pong_skeleton_ != nullptr)
        {
            pong_skeleton_->StopOfferService();
        }
    }

    // Creates Topic_B, so that the Master can find it.
    bool Offer()
    {
        pong_skeleton_ = CreateAndOffer<TopicBSkeleton>(kTopicBSpecifier);
        return pong_skeleton_ != nullptr;
    }

    // Finds Topic_A and subscribes to it. From then on the Reflector answers, either from the handler or, with
    // polling, as long as somebody calls Poll().
    bool Connect(const Reception reception)
    {
        ping_proxy_ = FindAndCreate<TopicAProxy>(kTopicASpecifier);
        if (ping_proxy_ == nullptr)
        {
            return false;
        }

        // The handler is registered before subscribing so that no notification is missed. With polling
        // there must be no handler at all: Send() skips the notification only when nobody has
        // registered one.
        //
        // Learning note: event-driven reception. Instead of a thread that polls in a loop,
        // mw::com calls the handler when a new sample is published. The handler takes no
        // arguments; it only says "something arrived", and GetNewSamples() fetches the data.
        // The lambda is `noexcept` because an exception escaping into mw::com's worker thread
        // would terminate the program.
        auto& ping_event = ping_proxy_->ping_;
        if (reception == Reception::kHandler &&
            !ping_event.SetReceiveHandler([this]() noexcept { OnPing(); }).has_value())
        {
            std::cerr << "Reflector: unable to set the receive handler on Topic_A\n";
            return false;
        }
        if (!ping_event.Subscribe(kMaxSamplesPerSubscription).has_value())
        {
            std::cerr << "Reflector: unable to subscribe to Topic_A\n";
            return false;
        }
        return true;
    }

    // Answers pings from the calling thread until `stop` is set. Only for Reception::kPolling.
    void Poll(const std::atomic<bool>& stop) noexcept
    {
        while (!stop.load(std::memory_order_relaxed))
        {
            AnswerNewPings();
        }
    }

    // Pings that could not be answered. Anything but zero means that the results cannot be trusted.
    std::uint64_t FailedEchoes() const noexcept
    {
        return failed_echoes_.load(std::memory_order_relaxed);
    }

  private:
    // Where this runs depends on the sender. In one process, mw::com calls receive handlers on a pool
    // of two worker threads, so a second invocation can start while the first is still returning. From
    // another process, the handler runs on the one thread that reads mw::com's socket. Proxy events and
    // skeleton events are not safe for concurrent use, hence the lock around everything the handler
    // touches.
    void OnPing() noexcept
    {
        const std::lock_guard<std::mutex> handler_lock{handler_mutex_};
        AnswerNewPings();
    }

    // Fetches every ping that has arrived since the last call and answers it. mw::com calls the lambda once for each.
    void AnswerNewPings() noexcept
    {
        // Learning note: this is where zero-copy shows. SamplePtr is a read-only smart pointer
        // straight into the sender's shared-memory slot: no bytes were copied to deliver it,
        // whatever the payload size. While the SamplePtr exists the slot stays reserved for
        // this reader; when it is destroyed (at the end of the lambda) the slot is released.
        // `(void)` marks that the returned Result is ignored on purpose.
        (void)ping_proxy_->ping_.GetNewSamples(
            [this](score::mw::com::SamplePtr<PingPongPayload> ping) noexcept { Echo(*ping); },
            kMaxSamplesPerSubscription);
    }

    // Answers one ping: take a free slot of Topic_B, fill it in, send it.
    void Echo(const PingPongPayload& ping) noexcept
    {
        // The ping leg ends here: the application holds the sample and can read it.
        const auto ping_received = Clock::now();

        // Learning note: Allocate() reserves a free slot in Topic_B's shared-memory pool and
        // returns a writable pointer to it (SampleAllocateePtr). The pong is built in place, in
        // the memory the Master will read, so Send() later does not copy it either.
        auto allocation = pong_skeleton_->pong_.Allocate();
        if (!allocation.has_value())
        {
            failed_echoes_.fetch_add(1U, std::memory_order_relaxed);
            return;
        }

        auto pong = std::move(allocation).value();
        pong->sequence_id = ping.sequence_id;
        pong->payload_size = ping.payload_size;
        pong->ping_received_ns = ToNanoseconds(ping_received);
        pong->echo_mode = ping.echo_mode;
        pong->reflector_cpu = pingpong::CurrentCpu();
        if (ping.echo_mode == EchoMode::kFullPayload)
        {
            // payload_size comes from shared memory, so it is clamped before it is used as a length.
            const auto size = static_cast<std::size_t>(
                std::min<std::uint64_t>(ping.payload_size, std::uint64_t{kMaxPayloadBytes}));
            std::memcpy(pong->data.data(), ping.data.data(), size);
        }

        // The pong leg starts here.
        pong->pong_sent_ns = ToNanoseconds(Clock::now());

        // Learning note: Send() takes the pointer by value, so std::move hands the slot over to
        // the middleware. After this line `pong` is empty and the sender can no longer write to a
        // sample that readers may already see. Ownership in the type system replaces a comment
        // saying "do not touch after sending".
        if (!pong_skeleton_->pong_.Send(std::move(pong)).has_value())
        {
            failed_echoes_.fetch_add(1U, std::memory_order_relaxed);
        }
    }

    // Declaration order matters: the proxy (and with it the handler that uses the skeleton) is
    // destroyed first.
    //
    // Learning note: C++ destroys members in the reverse order of their declaration. Declaring
    // the skeleton first means it is destroyed last, so a handler still running on the proxy can
    // never use a skeleton that is already gone.
    std::unique_ptr<TopicBSkeleton> pong_skeleton_;
    std::unique_ptr<TopicAProxy> ping_proxy_;
    std::mutex handler_mutex_;  // serialises OnPing(), see there
    std::atomic<std::uint64_t> failed_echoes_{0U};
};

// ---------------------------------------------------------------------------------------------
// Listener: an additional subscriber of Topic_A. Reads the header of every ping, answers nothing.
// ---------------------------------------------------------------------------------------------

// Stands for the other programs that read the same data in a real system. What it costs the Master to serve them
// shows in the round trip and in the send_call_* counters.
class Listener final
{
  public:
    Listener() = default;
    Listener(const Listener&) = delete;
    Listener& operator=(const Listener&) = delete;
    Listener(Listener&&) = delete;
    Listener& operator=(Listener&&) = delete;

    ~Listener()
    {
        if (ping_proxy_ != nullptr)
        {
            (void)ping_proxy_->ping_.UnsetReceiveHandler();
            ping_proxy_->ping_.Unsubscribe();
        }
    }

    // Same as Reflector::Connect(), but it needs a manifest that allows more subscribers.
    bool Connect(const Reception reception)
    {
        ping_proxy_ = FindAndCreate<TopicAProxy>(kTopicASpecifier);
        if (ping_proxy_ == nullptr)
        {
            return false;
        }
        auto& ping_event = ping_proxy_->ping_;
        if (reception == Reception::kHandler &&
            !ping_event.SetReceiveHandler([this]() noexcept { OnPing(); }).has_value())
        {
            std::cerr << "Listener: unable to set the receive handler on Topic_A\n";
            return false;
        }
        if (!ping_event.Subscribe(kMaxSamplesPerListener).has_value())
        {
            std::cerr << "Listener: unable to subscribe to Topic_A. The manifest needs a higher maxSubscribers and "
                      << "numberOfSampleSlots, see etc/mw_com_config_fanout.json\n";
            return false;
        }
        return true;
    }

    // Reads pings from the calling thread until a signal. Only for Reception::kPolling.
    void Poll() noexcept
    {
        while (!StopRequested())
        {
            ReadNewPings();
        }
    }

    // Pings that this listener has read.
    std::uint64_t Received() const noexcept
    {
        return received_.load(std::memory_order_relaxed);
    }

    // Sequence numbers this listener never saw. An event is not a queue: the sender reuses the oldest
    // free slot whether or not every subscriber has read it.
    std::uint64_t Missed() const noexcept
    {
        return missed_.load(std::memory_order_relaxed);
    }

  private:
    // The receive handler. It needs the lock for the same reason as Reflector::OnPing().
    void OnPing() noexcept
    {
        const std::lock_guard<std::mutex> handler_lock{handler_mutex_};
        ReadNewPings();
    }

    // Counts the new pings, and those in between that it never got to see.
    void ReadNewPings() noexcept
    {
        (void)ping_proxy_->ping_.GetNewSamples(
            [this](score::mw::com::SamplePtr<PingPongPayload> ping) noexcept {
                if (last_sequence_id_ != 0U && ping->sequence_id > last_sequence_id_ + 1U)
                {
                    missed_.fetch_add(ping->sequence_id - last_sequence_id_ - 1U, std::memory_order_relaxed);
                }
                last_sequence_id_ = ping->sequence_id;
                received_.fetch_add(1U, std::memory_order_relaxed);
            },
            kMaxSamplesPerListener);
    }

    std::unique_ptr<TopicAProxy> ping_proxy_;
    std::mutex handler_mutex_;            // serialises OnPing()
    std::uint64_t last_sequence_id_{0U};  // number of the last ping read, 0 before the first one
    std::atomic<std::uint64_t> received_{0U};
    std::atomic<std::uint64_t> missed_{0U};
};

// ---------------------------------------------------------------------------------------------
// Master: publishes pings on Topic_A and measures until the matching pong arrives on Topic_B.
// ---------------------------------------------------------------------------------------------

// What RoundTrip() returns: the measured times, or the reason why there are none.
//
// Learning note: a plain struct with a nullable error message, not an exception or a
// std::string. RoundTrip() runs inside the measured loop, where allocating memory would add
// latency; string literals live in read-only memory and cost nothing to return.
struct RoundTripResult
{
    pingpong::RoundTripRecord record{};
    const char* error{nullptr};  // nullptr on success
};

class Master final
{
  public:
    Master() = default;
    Master(const Master&) = delete;
    Master& operator=(const Master&) = delete;
    Master(Master&&) = delete;
    Master& operator=(Master&&) = delete;

    ~Master()
    {
        if (pong_proxy_ != nullptr)
        {
            (void)pong_proxy_->pong_.UnsetReceiveHandler();
            pong_proxy_->pong_.Unsubscribe();
        }
        if (ping_skeleton_ != nullptr)
        {
            ping_skeleton_->StopOfferService();
        }
    }

    // Creates Topic_A, so that the Reflector and the listeners can find it.
    bool Offer()
    {
        ping_skeleton_ = CreateAndOffer<TopicASkeleton>(kTopicASpecifier);
        return ping_skeleton_ != nullptr;
    }

    // Finds Topic_B and subscribes to it.
    bool Connect(const Reception reception)
    {
        reception_ = reception;
        pong_proxy_ = FindAndCreate<TopicBProxy>(kTopicBSpecifier);
        if (pong_proxy_ == nullptr)
        {
            return false;
        }

        auto& pong_event = pong_proxy_->pong_;
        if (reception == Reception::kHandler &&
            !pong_event.SetReceiveHandler([this]() noexcept { OnPong(); }).has_value())
        {
            std::cerr << "Master: unable to set the receive handler on Topic_B\n";
            return false;
        }
        if (!pong_event.Subscribe(kMaxSamplesPerSubscription).has_value())
        {
            std::cerr << "Master: unable to subscribe to Topic_B\n";
            return false;
        }
        return true;
    }

    // Pings sent before the Reflector has finished subscribing are lost, so the loop is retried
    // until one full round trip succeeds.
    bool Handshake()
    {
        const auto deadline = Clock::now() + kDiscoveryTimeout;
        while (!StopRequested() && Clock::now() < deadline)
        {
            if (RoundTrip(kMinPayloadBytes, EchoMode::kHeaderOnly, true, kHandshakeAttemptTimeout).error == nullptr)
            {
                return true;
            }
        }
        std::cerr << "Master: no pong received during the handshake. Is the reflector running?\n";
        return false;
    }

    // One ping-pong exchange. Called from the benchmark thread only.
    // Precondition: payload_bytes <= kMaxPayloadBytes.
    RoundTripResult RoundTrip(const std::size_t payload_bytes,
                              const EchoMode mode,
                              const bool fill_payload,
                              const std::chrono::nanoseconds timeout) noexcept
    {
        // Learning note: a fresh sequence id per ping lets the Master match each pong to its own
        // ping. A late pong from an earlier, timed-out iteration therefore cannot end the wait.
        // The fill byte changes with the id, so stale data from a reused slot is also detected.
        const auto sequence_id = ++last_sequence_id_;
        const auto fill = static_cast<std::uint8_t>(sequence_id);

        const auto allocate_time = Clock::now();
        auto allocation = ping_skeleton_->ping_.Allocate();
        if (!allocation.has_value())
        {
            return {{}, "Allocate() failed on Topic_A (no free sample slot)"};
        }

        auto ping = std::move(allocation).value();
        ping->sequence_id = sequence_id;
        ping->payload_size = payload_bytes;
        ping->ping_received_ns = 0;
        ping->pong_sent_ns = 0;
        ping->echo_mode = mode;
        ping->reflector_cpu = 0U;
        if (fill_payload)
        {
            // Learning note: this is the O(N) part an application always pays: producing the
            // data. At 10 MiB it is far bigger than the L2 cache (1 MiB per core on a Ryzen 7940HS),
            // so it also pushes other data out of the caches. That side effect is why
            // BM_PingPong_NoFill exists.
            std::memset(ping->data.data(), fill, payload_bytes);
        }

        // Learning note: the clock starts here, after the fill. Everything from this point to
        // the pong is middleware: publish, notify the reader, wake its thread, the Reflector's
        // work, and the same on the way back.
        const auto sender_cpu = pingpong::CurrentCpu();
        const auto send_time = Clock::now();
        if (!ping_skeleton_->ping_.Send(std::move(ping)).has_value())
        {
            return {{}, "Send() failed on Topic_A"};
        }
        // How long the sender itself was held up. With several subscribers in other processes this grows,
        // because Send() notifies them one after the other before it returns.
        const auto send_returned = Clock::now();

        const auto pong = (reception_ == Reception::kPolling) ? PollForPong(sequence_id, send_time + timeout)
                                                              : SleepUntilPong(sequence_id, timeout);
        if (!pong.has_value())
        {
            return {{}, "timed out waiting for the pong on Topic_B"};
        }
        if (!pong->intact)
        {
            return {{}, "pong payload does not match the ping payload"};
        }

        const pingpong::RoundTripTimestamps times{
            send_time, FromNanoseconds(pong->ping_received_ns), FromNanoseconds(pong->pong_sent_ns), pong->received_at};
        if (!times.InOrder())
        {
            return {{}, "timestamps out of order: Master and Reflector do not read the same clock"};
        }

        // The O(1) benchmark times the transfer only. The full-echo benchmark also times the
        // allocation and the O(N) fill, as the literal ping-pong flow prescribes.
        pingpong::RoundTripRecord record{};
        record.SetDurations(times, send_returned);
        if (mode == EchoMode::kFullPayload)
        {
            record.round_trip += pingpong::Nanoseconds(send_time - allocate_time);
        }
        record.sender_cpu = sender_cpu;
        record.reflector_cpu = static_cast<std::uint16_t>(pong->reflector_cpu);
        record.receiver_cpu = pong->receiver_cpu;
        return {record, nullptr};
    }

  private:
    // What is kept of a pong. The pong itself lives in a slot that has to go back to mw::com quickly.
    struct PongRecord
    {
        std::uint64_t sequence_id{0U};
        Clock::time_point received_at{};
        std::int64_t ping_received_ns{0};
        std::int64_t pong_sent_ns{0};
        std::uint32_t reflector_cpu{0U};
        std::uint16_t receiver_cpu{0U};
        bool intact{true};
    };

    // Reception::kHandler: waits until OnPong() has seen the pong.
    std::optional<PongRecord> SleepUntilPong(const std::uint64_t sequence_id,
                                             const std::chrono::nanoseconds timeout) noexcept
    {
        // Learning note: the condition-variable pattern. wait_for() releases the mutex, sleeps
        // until notified (or until the timeout), then re-locks the mutex and checks the
        // predicate. The predicate is essential for two reasons:
        //   - spurious wake-ups: a condition variable may wake without a notify;
        //   - lost wake-ups: if the pong arrived before this thread started waiting, the
        //     predicate is already true and wait_for() returns at once instead of sleeping.
        // Sleeping instead of spinning keeps the CPU free, but costs a scheduler wake-up of a few
        // microseconds. That wake-up is NOT in the measurement: the receive timestamp was taken
        // in OnPong() before the notify.
        std::unique_lock<std::mutex> lock{pong_mutex_};
        const bool received = pong_received_.wait_for(lock, timeout, [this, sequence_id]() noexcept {
            return last_pong_.sequence_id == sequence_id;
        });
        return received ? std::optional<PongRecord>{last_pong_} : std::nullopt;
    }

    // Reception::kPolling: looks for the pong until it is there. No other thread is involved.
    std::optional<PongRecord> PollForPong(const std::uint64_t sequence_id, const Clock::time_point deadline) noexcept
    {
        for (std::uint32_t attempts{1U};; ++attempts)
        {
            const auto newest = ReadNewestPong();
            if (newest.has_value() && newest->sequence_id == sequence_id)
            {
                return newest;
            }
            // Reading the clock costs a good part of a poll, so it is done only now and then.
            if (attempts % 1024U == 0U && Clock::now() > deadline)
            {
                return std::nullopt;
            }
        }
    }

    // Runs on a thread of mw::com. The final timestamp is taken here, before the benchmark
    // thread is woken, so that the harness' own wake-up is not counted as IPC latency.
    //
    // Three rules keep this correct, given that mw::com may run two invocations at once:
    //  - handler_mutex_ serialises all access to the proxy event (it is not thread-safe);
    //  - the benchmark thread is woken only after GetNewSamples() has returned. Waking it from
    //    inside the callback would let the next ping go out while this invocation is still reading;
    //  - it is woken only after handler_mutex_ has been released. It may take over the CPU of this
    //    thread at once, and the handler for the next pong would then wait for a lock whose owner is
    //    not running. That wait of the harness for itself would be counted as latency.
    void OnPong() noexcept
    {
        std::optional<PongRecord> newest{};
        {
            const std::lock_guard<std::mutex> handler_lock{handler_mutex_};
            newest = ReadNewestPong();
        }
        if (!newest.has_value())
        {
            return;  // an earlier invocation already consumed the sample
        }

        // Learning note: the extra braces form a scope, so the lock is released before
        // notify_one(). Notifying while holding the lock would let the woken thread run straight
        // into a locked mutex and sleep again ("hurry up and wait").
        {
            const std::lock_guard<std::mutex> lock{pong_mutex_};
            if (newest->sequence_id > last_pong_.sequence_id)
            {
                last_pong_ = *newest;
            }
        }
        pong_received_.notify_one();
    }

    // The pong leg ends when the callback runs: from then on the application holds the sample. That is
    // the same point at which the Reflector ends the ping leg, and it exists in both reception modes.
    std::optional<PongRecord> ReadNewestPong() noexcept
    {
        std::optional<PongRecord> newest{};
        (void)pong_proxy_->pong_.GetNewSamples(
            [&newest](score::mw::com::SamplePtr<PingPongPayload> pong) noexcept {
                const auto received_at = Clock::now();
                if (!newest.has_value() || pong->sequence_id > newest->sequence_id)
                {
                    newest = PongRecord{pong->sequence_id,
                                        received_at,
                                        pong->ping_received_ns,
                                        pong->pong_sent_ns,
                                        pong->reflector_cpu,
                                        pingpong::CurrentCpu(),
                                        IsIntact(*pong)};
                }
            },
            kMaxSamplesPerSubscription);
        return newest;
    }

    // Spot check of the first and last byte, so that the check itself stays O(1).
    static bool IsIntact(const PingPongPayload& pong) noexcept
    {
        if (pong.echo_mode != EchoMode::kFullPayload || pong.payload_size == 0U)
        {
            return true;
        }
        if (pong.payload_size > kMaxPayloadBytes)
        {
            return false;
        }
        const auto fill = static_cast<std::uint8_t>(pong.sequence_id);
        const auto last = static_cast<std::size_t>(pong.payload_size) - 1U;
        return pong.data[0U] == fill && pong.data[last] == fill;
    }

    std::unique_ptr<TopicASkeleton> ping_skeleton_;
    std::unique_ptr<TopicBProxy> pong_proxy_;

    Reception reception_{Reception::kHandler};
    std::uint64_t last_sequence_id_{0U};  // benchmark thread only

    // The rest is used with Reception::kHandler only.
    std::mutex handler_mutex_;  // guards pong_proxy_ against overlapping calls of OnPong()
    std::mutex pong_mutex_;
    std::condition_variable pong_received_;
    PongRecord last_pong_{};  // guarded by pong_mutex_
};

// Non-owning. Set by main() before the benchmarks run and cleared before the Master is destroyed.
Master* g_master{nullptr};

// ---------------------------------------------------------------------------------------------
// Benchmarks
// ---------------------------------------------------------------------------------------------

// Gives up on this benchmark. The message appears in the output, and the program returns an error at the end.
void Fail(benchmark::State& state, const char* const message)
{
    g_benchmark_failed.store(true, std::memory_order_relaxed);
    state.SkipWithError(message);
}

// The loop behind all three benchmarks. They differ in who touches the payload:
//
//   mode          kHeaderOnly: the Reflector answers with a header. kFullPayload: it copies all bytes back.
//   fill_payload  whether the Master writes the payload before it sends the ping. Must be true for
//                 kFullPayload, because the check of the answer relies on it.
void RunPingPong(benchmark::State& state, const EchoMode mode, const bool fill_payload)
{
    const auto payload_bytes = static_cast<std::size_t>(state.range(0));

    // Things that would make the measurement impossible or wrong.
    if (g_master == nullptr)
    {
        Fail(state, "master is not initialised");
        return;
    }
    if (payload_bytes > kMaxPayloadBytes)
    {
        Fail(state, "payload size exceeds the compiled slot capacity");
        return;
    }

    if (state.max_iterations > pingpong::RoundTripRecorder::kMaxRoundTrips)
    {
        Fail(state, "too many round trips to record, use a shorter --benchmark_min_time");
        return;
    }
    pingpong::RoundTripRecorder recorder{state.max_iterations};

    // Learning note: `for (auto _ : state)` is Google Benchmark's measured loop. The library
    // decides how many iterations to run: it keeps going until the results are statistically
    // stable or --benchmark_min_time has passed. With UseManualTime() (set in the registration
    // below) it does not time the loop body itself; it adds up the values given to
    // SetIterationTime(). That way only the round trip counts, not the bookkeeping around it.
    const auto wall_start = Clock::now();
    for (auto _ : state)
    {
        if (StopRequested())
        {
            Fail(state, "interrupted");
            break;
        }

        const auto result = g_master->RoundTrip(payload_bytes, mode, fill_payload, kRoundTripTimeout);
        if (result.error != nullptr)
        {
            Fail(state, result.error);
            break;
        }

        // Manual timing: the reported time is the round-trip time itself, not the loop body.
        const std::chrono::nanoseconds round_trip{result.record.round_trip};
        state.SetIterationTime(std::chrono::duration<double>(round_trip).count());
        recorder.Add(result.record);
    }
    recorder.Report(state, payload_bytes, Clock::now() - wall_start);

    // Google Benchmark derives items_per_second / bytes_per_second from the summed round-trip time.
    state.SetItemsProcessed(state.iterations());
    state.SetBytesProcessed(state.iterations() * static_cast<std::int64_t>(payload_bytes));
    state.SetComplexityN(static_cast<std::int64_t>(payload_bytes));
}

// Zero-copy transfer right after the payload was produced. The fill itself is not timed.
static void BM_PingPong(benchmark::State& state)
{
    RunPingPong(state, EchoMode::kHeaderOnly, true);
}

// Zero-copy transfer with untouched payload bytes: no cache eviction by the fill. Expected: O(1).
static void BM_PingPong_NoFill(benchmark::State& state)
{
    RunPingPong(state, EchoMode::kHeaderOnly, false);
}

// Literal "same data back" flow, including the fill and the Reflector's copy. Expected: O(N).
static void BM_PingPong_FullEcho(benchmark::State& state)
{
    RunPingPong(state, EchoMode::kFullPayload, true);
}

// Range(64, 10 << 20) with multiplier 8 yields 64 B, 512 B, 4 KiB, 32 KiB, 256 KiB, 2 MiB, 10 MiB.
// Complexity() makes Google Benchmark fit and report the big-O curve over those sizes.
//
// Learning note: the BENCHMARK macro registers the function in a global list at program start
// (static initialisation), and RunSpecifiedBenchmarks() in main() runs that list. The builder
// calls configure each benchmark:
//   RangeMultiplier/Range  the payload sizes, passed to the function as state.range(0)
//   ArgName                the label in the output, e.g. "BM_PingPong/bytes:4096"
//   UseManualTime          time = sum of SetIterationTime(), see RunPingPong()
//   MinWarmUpTime(0.1)     0.1 s of unrecorded iterations first, so that caches, page tables
//                          and CPU frequency settle before measuring
//   Unit                   print microseconds
//   Complexity             after the last size, fit O(1), O(N), O(N log N), ... and report the
//                          best fit as the "_BigO" row, with its error as the "_RMS" row
BENCHMARK(BM_PingPong)
    ->RangeMultiplier(8)
    ->Range(static_cast<std::int64_t>(kMinPayloadBytes), static_cast<std::int64_t>(kMaxPayloadBytes))
    ->ArgName("bytes")
    ->UseManualTime()
    ->MinWarmUpTime(0.1)
    ->Unit(benchmark::kMicrosecond)
    ->Complexity();

BENCHMARK(BM_PingPong_NoFill)
    ->RangeMultiplier(8)
    ->Range(static_cast<std::int64_t>(kMinPayloadBytes), static_cast<std::int64_t>(kMaxPayloadBytes))
    ->ArgName("bytes")
    ->UseManualTime()
    ->MinWarmUpTime(0.1)
    ->Unit(benchmark::kMicrosecond)
    ->Complexity();

BENCHMARK(BM_PingPong_FullEcho)
    ->RangeMultiplier(8)
    ->Range(static_cast<std::int64_t>(kMinPayloadBytes), static_cast<std::int64_t>(kMaxPayloadBytes))
    ->ArgName("bytes")
    ->UseManualTime()
    ->MinWarmUpTime(0.1)
    ->Unit(benchmark::kMicrosecond)
    ->Complexity();

// ---------------------------------------------------------------------------------------------
// Command line
// ---------------------------------------------------------------------------------------------

// What this process does.
enum class Role
{
    kBoth,       // Master and Reflector together, in one process
    kMaster,     // sends pings and measures
    kReflector,  // answers pings
    kListener,   // reads pings and answers nothing
};

// The command line. PrintUsage() explains the flags.
struct Options
{
    Role role{Role::kBoth};
    Reception reception{Reception::kHandler};
    int listeners{0};                           // additional subscribers in the Reflector's process
    std::optional<pingpong::CorePair> cores{};  // only for two polling threads in one process
    std::string manifest{"src/benchmark/etc/mw_com_config.json"};
    std::vector<char*> benchmark_args{};  // everything that is left for Google Benchmark
};

void PrintUsage(const char* const program)
{
    std::cerr
        << "Usage: " << program << " [options] [Google Benchmark flags]\n"
        << "  --role=both|master|reflector|listener   which side(s) this process plays (default: both)\n"
        << "  --reception=handler|polling             sleep until notified, or keep looking (default: handler)\n"
        << "  --listeners=N                           N more subscribers in the Reflector's process, 0 to "
        << kMaxListenersInProcess << "\n"
        << "  --cores=<master>,<reflector>            pin the two polling threads of a single process\n"
        << "  --service_instance_manifest=<file>      mw_com_config.json\n";
}

std::optional<Role> ParseRole(const std::string_view text)
{
    if (text == "both")
    {
        return Role::kBoth;
    }
    if (text == "master")
    {
        return Role::kMaster;
    }
    if (text == "reflector")
    {
        return Role::kReflector;
    }
    if (text == "listener")
    {
        return Role::kListener;
    }
    return std::nullopt;
}

// Picks out the flags of this program and leaves all others to Google Benchmark, which reports the ones that it does
// not know either. If the command line makes no sense, it explains the first problem on stderr and returns nothing.
std::optional<Options> ParseOptions(const int argc, char** const argv)
{
    constexpr std::string_view kManifestFlag{"--service_instance_manifest"};

    Options options{};
    options.benchmark_args.push_back(argv[0]);

    for (int index = 1; index < argc; ++index)
    {
        const std::string_view argument{argv[index]};
        bool valid{true};
        if (const auto role_text = pingpong::FlagValue(argument, "--role"))
        {
            const auto role = ParseRole(*role_text);
            valid = role.has_value();
            options.role = role.value_or(Role::kBoth);
        }
        else if (const auto reception_text = pingpong::FlagValue(argument, "--reception"))
        {
            const auto reception = pingpong::ParseReception(*reception_text);
            valid = reception.has_value();
            options.reception = reception.value_or(Reception::kHandler);
        }
        else if (const auto listeners_text = pingpong::FlagValue(argument, "--listeners"))
        {
            const auto listeners = pingpong::ParseNumber(*listeners_text);
            valid = listeners.has_value() && *listeners <= kMaxListenersInProcess;
            options.listeners = listeners.value_or(0);
        }
        else if (const auto cores_text = pingpong::FlagValue(argument, "--cores"))
        {
            options.cores = pingpong::ParseCores(*cores_text);
            valid = options.cores.has_value();
        }
        else if (const auto manifest_text = pingpong::FlagValue(argument, kManifestFlag))
        {
            options.manifest = std::string{*manifest_text};
        }
        else if (argument == kManifestFlag)
        {
            valid = (index + 1 < argc);
            if (valid)
            {
                options.manifest = argv[++index];
            }
        }
        else
        {
            options.benchmark_args.push_back(argv[index]);
        }
        if (!valid)
        {
            std::cerr << "Invalid argument '" << argument << "'\n";
            return std::nullopt;
        }
    }

    // Every flag is fine on its own. These are combinations that would not do what one expects.
    const bool polling = options.reception == Reception::kPolling;
    if (options.listeners > 0 && options.role != Role::kBoth && options.role != Role::kReflector)
    {
        std::cerr << "--listeners adds subscribers to the Reflector's process, so it needs --role=both or reflector\n";
        return std::nullopt;
    }
    if (options.listeners > 0 && polling)
    {
        std::cerr << "A polling listener needs a CPU of its own: start it with --role=listener\n";
        return std::nullopt;
    }
    if (options.cores.has_value() && !(polling && options.role == Role::kBoth))
    {
        std::cerr << "--cores pins the two polling threads, so it needs --role=both and --reception=polling. "
                  << "Otherwise use taskset\n";
        return std::nullopt;
    }
    return options;
}

// The Reflector's thread for --role=both --reception=polling. Stops and joins on destruction, so that
// no early return can leave the thread running while the Reflector is destroyed.
class PollingThread final
{
  public:
    PollingThread() = default;
    PollingThread(const PollingThread&) = delete;
    PollingThread& operator=(const PollingThread&) = delete;
    PollingThread(PollingThread&&) = delete;
    PollingThread& operator=(PollingThread&&) = delete;

    ~PollingThread()
    {
        Stop();
    }

    void Start(Reflector& reflector, const std::optional<pingpong::CorePair>& cores)
    {
        thread_ = std::thread{[this, &reflector, cores]() {
            if (!cores.has_value() || pingpong::PinThisThread(cores->reflector))
            {
                reflector.Poll(stop_);
            }
        }};
    }

    void Stop()
    {
        stop_.store(true, std::memory_order_relaxed);
        if (thread_.joinable())
        {
            thread_.join();
        }
    }

  private:
    std::atomic<bool> stop_{false};
    std::thread thread_;
};

}  // namespace

int main(int argc, char** argv)
{
    // --- 1. Command line, signals, memory, runtime of mw::com ---
    auto parsed = ParseOptions(argc, argv);
    if (!parsed.has_value())
    {
        PrintUsage(argv[0]);
        return EXIT_FAILURE;
    }
    auto& options = *parsed;

    // Learning note: SIGINT is Ctrl+C, SIGTERM is what `kill` and the run script send. Handling
    // them lets the loops stop cleanly, so the destructors run: handlers are unset, subscriptions
    // end and the services are no longer offered. Some files can still stay in /dev/shm. That is
    // LoLa's crash recovery at work, not a leak, see docs/05-lola-internals.md.
    (void)::sem_init(&g_stop_semaphore, 0, 0U);
    std::signal(SIGINT, HandleSignal);
    std::signal(SIGTERM, HandleSignal);

    score::cpp::set_assertion_handler(ReportFailedAssertion);
    pingpong::LockMemory();

    // Learning note: the runtime must be initialised before any skeleton or proxy is created. It
    // reads the manifest and starts mw::com's internal threads, including the worker threads
    // that later call the receive handlers.
    //
    // RuntimeConfiguration(Path) takes the manifest path directly. It is unchanged from
    // score_communication v0.1.1 to v0.7.0, unlike the argc/argv overload: it was deprecated in
    // v0.5.0 and removed in v0.7.0 (the command-line form now takes a span of zstring_view).
    score::mw::com::runtime::InitializeRuntime(
        score::mw::com::runtime::RuntimeConfiguration{score::filesystem::Path{options.manifest}});

    // --- 2. A listener process: read pings until a signal arrives ---
    if (options.role == Role::kListener)
    {
        Listener listener{};
        if (!listener.Connect(options.reception))
        {
            return EXIT_FAILURE;
        }
        std::cout << "Listener ready. Waiting for SIGINT/SIGTERM..." << std::endl;
        if (options.reception == Reception::kPolling)
        {
            listener.Poll();
        }
        else
        {
            WaitForStop();
        }
        std::cout << "Listener stopped, received " << listener.Received() << ", missed " << listener.Missed()
                  << std::endl;
        return EXIT_SUCCESS;
    }

    // --- 3. Create the two sides that this process plays, and connect them ---
    const bool run_master = options.role != Role::kReflector;
    const bool run_reflector = options.role != Role::kMaster;

    auto master = run_master ? std::make_unique<Master>() : nullptr;
    auto reflector = run_reflector ? std::make_unique<Reflector>() : nullptr;

    // Both sides offer first and connect afterwards, so the start order of two processes (or of the
    // two halves of one process) does not matter.
    if ((master != nullptr && !master->Offer()) || (reflector != nullptr && !reflector->Offer()))
    {
        return EXIT_FAILURE;
    }
    // The listeners connect before the Reflector. mw::com calls the handlers of one process in the
    // order in which they were registered, so the Reflector is served last and the round trip shows
    // what the last subscriber in line has to wait for.
    std::vector<std::unique_ptr<Listener>> listeners{};
    for (int count = 0; count < options.listeners; ++count)
    {
        listeners.push_back(std::make_unique<Listener>());
        if (!listeners.back()->Connect(options.reception))
        {
            return EXIT_FAILURE;
        }
    }
    if ((reflector != nullptr && !reflector->Connect(options.reception)) ||
        (master != nullptr && !master->Connect(options.reception)))
    {
        return EXIT_FAILURE;
    }

    // --- 4. A Reflector process: answer pings until a signal arrives ---
    if (master == nullptr)
    {
        std::cout << "Reflector ready. Waiting for SIGINT/SIGTERM..." << std::endl;
        if (options.reception == Reception::kPolling)
        {
            reflector->Poll(g_stop_requested);
        }
        else
        {
            WaitForStop();
        }
        const auto failed_echoes = reflector->FailedEchoes();
        std::cout << "Reflector stopped, failed echoes: " << failed_echoes << std::endl;
        return (failed_echoes == 0U) ? EXIT_SUCCESS : EXIT_FAILURE;
    }

    // --- 5. From here on this process is the Master, alone or with the Reflector next to it ---
    //
    // In one process with polling, the Reflector needs a thread of its own next to the benchmark
    // thread. Both spin without ever sleeping, so each must have a CPU to itself. The scheduler may
    // not see to that (docs/04), hence the explicit pinning.
    PollingThread polling_thread{};
    if (reflector != nullptr && options.reception == Reception::kPolling)
    {
        if (options.cores.has_value() && !pingpong::PinThisThread(options.cores->master))
        {
            return EXIT_FAILURE;
        }
        polling_thread.Start(*reflector, options.cores);
    }

    if (!master->Handshake())
    {
        return EXIT_FAILURE;
    }

    // --- 6. Hand over to Google Benchmark ---
    //
    // It gets an argc and argv of its own, with the flags that ParseOptions() has left over. argv ends with a
    // null pointer by convention.
    auto benchmark_argc = static_cast<int>(options.benchmark_args.size());
    options.benchmark_args.push_back(nullptr);
    benchmark::Initialize(&benchmark_argc, options.benchmark_args.data());
    if (benchmark::ReportUnrecognizedArguments(benchmark_argc, options.benchmark_args.data()))
    {
        PrintUsage(argv[0]);
        return EXIT_FAILURE;
    }

    // Goes into the "context" block at the top of the result file.
    benchmark::AddCustomContext("transport", "score::mw::com (LoLa shared memory)");
    benchmark::AddCustomContext("topology", options.role == Role::kBoth ? "single process" : "two processes");
    benchmark::AddCustomContext("reception", pingpong::Name(options.reception));
    benchmark::AddCustomContext("listeners_in_process", std::to_string(options.listeners));
    benchmark::AddCustomContext("slot_capacity_bytes", std::to_string(kMaxPayloadBytes));
    pingpong::AddEnvironmentContext();

    // Learning note: BENCHMARK functions are plain functions without parameters for our objects,
    // so they reach the Master through this global. It is a raw, non-owning pointer:
    // `master` (the unique_ptr) still owns the object and destroys it at the end of main().
    g_master = master.get();
    benchmark::RunSpecifiedBenchmarks();
    benchmark::Shutdown();
    g_master = nullptr;
    polling_thread.Stop();

    // --- 7. The exit status tells run_benchmark.sh whether the results are good ---
    if (reflector != nullptr && reflector->FailedEchoes() != 0U)
    {
        std::cerr << "Reflector failed to echo " << reflector->FailedEchoes() << " ping(s)\n";
        return EXIT_FAILURE;
    }
    return g_benchmark_failed.load(std::memory_order_relaxed) ? EXIT_FAILURE : EXIT_SUCCESS;
}
