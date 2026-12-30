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

// The ping-pong of pingpong_bench.cpp without the middleware: how fast could it be at best?
//
// A round trip through mw::com is made of two parts. One is the kernel putting a thread to sleep and
// waking it up again, which any solution has to pay. The other is what mw::com adds on top. This program
// measures the first part alone, so that the second one is a subtraction:
//
//   BM_Baseline_Futex       The receiver sleeps on a futex, the primitive under every mutex and condition
//                           variable on Linux. Compare with BM_PingPong_NoFill in ONE process, where
//                           mw::com wakes a worker thread through a condition variable.
//   BM_Baseline_UnixSocket  The receiver sleeps in poll() on a Unix domain socket. Sender and receiver make
//                           the system calls that LoLa makes for a notification (score_communication 0.7.0,
//                           score/message_passing/unix_domain): one sendmsg() with a 3-byte header and a
//                           9-byte body, one poll(), two recvmsg(). Compare with BM_PingPong_NoFill in TWO
//                           processes.
//   BM_Baseline_Spin        The receiver reads one atomic in a loop. Compare with --reception=polling.
//
// --reception=handler (the default) runs the first two, --reception=polling the third. In all of them the
// message itself is a cache line in shared memory. There is no payload: mw::com's transfer does not depend
// on its size, so one number is enough.
//
// Roles, timestamps and counters are those of pingpong_bench.cpp. Reading order: Mailbox, Channel::Publish,
// Channel::Wait, Reflect, Master::RoundTrip. The rest is setup.

#include "src/benchmark/command_line.h"
#include "src/benchmark/linux_environment.h"
#include "src/benchmark/round_trip_report.h"

#include <benchmark/benchmark.h>

#include <linux/futex.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/un.h>
#include <unistd.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <new>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

namespace
{

using pingpong::Clock;
using pingpong::Reception;

using namespace std::chrono_literals;

constexpr auto kConnectTimeout{30s};           // how long the Master waits for the Reflector to start
constexpr auto kConnectRetryInterval{50ms};    // and how often it tries
constexpr unsigned int kWatchdogSeconds{30U};  // see Watchdog

// ---------------------------------------------------------------------------------------------
// Shared memory
// ---------------------------------------------------------------------------------------------

// How the sender tells the receiver that there is a new message.
enum class Mechanism : std::uint32_t
{
    kFutex,
    kUnixSocket,
    kSpin,
    kNone,  // tells the Reflector that there is no next message
};

// One direction of the exchange. `sequence` says which message is in the box, and doubles as the futex
// word. The other fields are written before it and read after it.
//
// Learning note: storing `sequence` with memory_order_release and loading it with memory_order_acquire is
// what makes that safe. Whoever sees the new number is guaranteed to see everything that was written before
// it. Without that, the CPU or the compiler could make the number visible first.
//
// alignas(64) gives each box a cache line of its own. Two CPUs writing to one line would keep taking it
// away from each other ("false sharing").
struct alignas(64) Mailbox
{
    std::atomic<std::uint32_t> sequence{0U};
    Mechanism next_mechanism{Mechanism::kFutex};  // ping: how the next ping will be sent
    std::int64_t ping_received_ns{0};             // pong: the Reflector's timestamps and CPU
    std::int64_t pong_sent_ns{0};
    std::uint32_t reflector_cpu{0U};
};

// Everything that the two sides share: a box for each direction.
struct SharedState
{
    Mailbox ping{};
    Mailbox pong{};
};

static_assert(std::atomic<std::uint32_t>::is_always_lock_free, "a futex word has to be a plain 32-bit integer");
static_assert(sizeof(std::atomic<std::uint32_t>) == sizeof(std::uint32_t), "same");

// ---------------------------------------------------------------------------------------------
// System calls
// ---------------------------------------------------------------------------------------------

// For errors while the connection is being set up: prints the reason and ends the program.
[[noreturn]] void Die(const char* const what)
{
    std::cerr << what << " failed: " << std::strerror(errno) << '\n';
    std::exit(EXIT_FAILURE);
}

// Closes a file descriptor when it goes out of scope.
class FileDescriptor final
{
  public:
    explicit FileDescriptor(const int fd = -1) noexcept : fd_{fd} {}
    FileDescriptor(const FileDescriptor&) = delete;
    FileDescriptor& operator=(const FileDescriptor&) = delete;
    FileDescriptor(FileDescriptor&& other) noexcept : fd_{std::exchange(other.fd_, -1)} {}
    FileDescriptor& operator=(FileDescriptor&& other) noexcept
    {
        std::swap(fd_, other.fd_);
        return *this;
    }
    ~FileDescriptor()
    {
        if (fd_ >= 0)
        {
            (void)::close(fd_);
        }
    }
    int Get() const noexcept
    {
        return fd_;
    }

  private:
    int fd_;
};

// Learning note: a futex ("fast user-space mutex") is an integer in memory plus a queue of sleepers that
// the kernel keeps for its address. FUTEX_WAIT sleeps only if the integer still has the value the caller
// has seen, which closes the gap between checking and sleeping. glibc has no wrapper for it. The _PRIVATE
// variants are slightly cheaper but work inside one process only, so they are not used here.
void FutexWait(std::atomic<std::uint32_t>& word, const std::uint32_t seen) noexcept
{
    (void)::syscall(SYS_futex, &word, FUTEX_WAIT, seen, nullptr, nullptr, 0);
}

void FutexWake(std::atomic<std::uint32_t>& word) noexcept
{
    (void)::syscall(SYS_futex, &word, FUTEX_WAKE, 1, nullptr, nullptr, 0);
}

// The size of a LoLa event notification: one byte for the kind of message, eight that name the event.
using NotificationBody = std::array<std::uint8_t, 9U>;

// Same shape as UnixDomainEngine::SendProtocolMessage(): a type, a size and the body in one system call.
bool SendNotification(const int fd) noexcept
{
    std::uint8_t type{0U};
    NotificationBody body{};
    auto size = static_cast<std::uint16_t>(body.size());
    std::array<struct iovec, 3U> parts{{{&type, sizeof(type)}, {&size, sizeof(size)}, {body.data(), body.size()}}};
    struct msghdr message
    {
    };
    message.msg_iov = parts.data();
    message.msg_iovlen = parts.size();
    return ::sendmsg(fd, &message, MSG_WAITALL | MSG_NOSIGNAL) > 0;
}

// Same shape as UnixDomainEngine::RunOnThread() and ReceiveProtocolMessage(): sleep in poll(), read the
// header, then read as many bytes as it announces. False if the other side has gone.
bool ReceiveNotification(const int fd) noexcept
{
    struct pollfd readable
    {
        fd, POLLIN, 0
    };
    while (::poll(&readable, 1U, -1) < 0)
    {
        if (errno != EINTR)
        {
            return false;
        }
    }

    std::uint8_t type{0U};
    std::uint16_t size{0U};
    std::array<struct iovec, 2U> header{{{&type, sizeof(type)}, {&size, sizeof(size)}}};
    struct msghdr message
    {
    };
    message.msg_iov = header.data();
    message.msg_iovlen = header.size();
    if (::recvmsg(fd, &message, MSG_WAITALL | MSG_NOSIGNAL) <= 0)
    {
        return false;
    }

    NotificationBody body{};
    struct iovec body_part
    {
        body.data(), body.size()
    };
    message.msg_iov = &body_part;
    message.msg_iovlen = 1U;
    return size == body.size() && ::recvmsg(fd, &message, MSG_WAITALL | MSG_NOSIGNAL) == static_cast<ssize_t>(size);
}

// ---------------------------------------------------------------------------------------------
// Channel: the shared memory and the socket between the two sides
// ---------------------------------------------------------------------------------------------

// Each side has one. Publish() and Wait() are all that the two sides ever do with each other, so this is where the
// three mechanisms differ.
class Channel final
{
  public:
    // Makes the shared memory behind memory_fd part of this process. MAP_POPULATE touches it right away, so that no
    // page fault happens during the measurement.
    Channel(FileDescriptor socket, const int memory_fd) : socket_{std::move(socket)}
    {
        void* const address =
            ::mmap(nullptr, sizeof(SharedState), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, memory_fd, 0);
        if (address == MAP_FAILED)
        {
            Die("mmap()");
        }
        state_ = static_cast<SharedState*>(address);
    }
    Channel(const Channel&) = delete;
    Channel& operator=(const Channel&) = delete;
    Channel(Channel&&) = delete;
    Channel& operator=(Channel&&) = delete;
    ~Channel()
    {
        (void)::munmap(state_, sizeof(SharedState));
    }

    Mailbox& Ping() noexcept
    {
        return state_->ping;
    }
    Mailbox& Pong() noexcept
    {
        return state_->pong;
    }

    // Makes the message in `box` visible under this number and wakes the receiver.
    void Publish(const Mechanism mechanism, Mailbox& box, const std::uint32_t sequence) noexcept
    {
        box.sequence.store(sequence, std::memory_order_release);
        if (mechanism == Mechanism::kFutex)
        {
            FutexWake(box.sequence);
        }
        else if (mechanism == Mechanism::kUnixSocket)
        {
            // An error means that the other side has gone. The next Wait() finds that out.
            (void)SendNotification(socket_.Get());
        }
    }

    // Returns once `box` holds the message with this number, or false if the other side has gone.
    //
    // There is no timeout on purpose. The kernel would have to start and cancel a timer for every
    // message, on the path that is being measured. The Watchdog below covers a whole run instead.
    bool Wait(const Mechanism mechanism, Mailbox& box, const std::uint32_t sequence) noexcept
    {
        if (mechanism == Mechanism::kUnixSocket)
        {
            return ReceiveNotification(socket_.Get()) && box.sequence.load(std::memory_order_acquire) == sequence;
        }
        for (;;)
        {
            const auto seen = box.sequence.load(std::memory_order_acquire);
            if (seen == sequence)
            {
                return true;
            }
            if (mechanism == Mechanism::kFutex)
            {
                FutexWait(box.sequence, seen);
            }
        }
    }

  private:
    FileDescriptor socket_;
    SharedState* state_{nullptr};
};

// ---------------------------------------------------------------------------------------------
// Connection setup. The Reflector listens, the Master connects and receives the shared memory.
// ---------------------------------------------------------------------------------------------
//
// Learning note: two Linux features keep this free of leftovers. A socket name that starts with a NUL byte
// is "abstract": it lives in the kernel, not in the file system, and disappears with the socket.
// memfd_create() makes shared memory without a name, and a file descriptor for it can be sent over a Unix
// domain socket (SCM_RIGHTS). Nothing has to be deleted afterwards, not even after a crash.

// The address of a Unix domain socket. For an abstract name the length says where the name ends.
struct SocketAddress
{
    struct sockaddr_un address
    {
    };
    socklen_t length{0U};
};

// The name under which the two sides meet. The first byte stays zero, which makes the name abstract.
SocketAddress RendezvousAddress() noexcept
{
    constexpr std::string_view kName{"scrample-pingpong-baseline"};
    SocketAddress result{};
    result.address.sun_family = AF_UNIX;
    static_assert(kName.size() + 1U <= sizeof(result.address.sun_path));
    (void)std::memcpy(&result.address.sun_path[1], kName.data(), kName.size());
    result.length = static_cast<socklen_t>(offsetof(struct sockaddr_un, sun_path) + 1U + kName.size());
    return result;
}

// Reflector, first step: a socket to which the Master can connect.
FileDescriptor ListenForMaster()
{
    FileDescriptor listener{::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0)};
    const auto rendezvous = RendezvousAddress();
    if (listener.Get() < 0 ||
        ::bind(listener.Get(), reinterpret_cast<const struct sockaddr*>(&rendezvous.address), rendezvous.length) != 0 ||
        ::listen(listener.Get(), 1) != 0)
    {
        Die("Listening for the Master (is another baseline benchmark running?)");
    }
    return listener;
}

// The control message that carries one file descriptor needs a specially aligned buffer.
union DescriptorMessage
{
    struct cmsghdr header;
    std::array<char, CMSG_SPACE(sizeof(int))> buffer;
};

// Reflector, second step: wait for the Master, create the shared memory and send it over. What is sent is a file
// descriptor. It travels in the "control" part of a message, next to one byte of ordinary data, because a message
// must have at least that.
std::unique_ptr<Channel> AcceptMaster(const FileDescriptor& listener)
{
    FileDescriptor socket{::accept4(listener.Get(), nullptr, nullptr, SOCK_CLOEXEC)};
    const FileDescriptor memory{::memfd_create("scrample-pingpong-baseline", MFD_CLOEXEC)};
    if (socket.Get() < 0 || memory.Get() < 0 || ::ftruncate(memory.Get(), sizeof(SharedState)) != 0)
    {
        Die("Setting up the shared memory");
    }

    char payload{0};
    struct iovec part
    {
        &payload, sizeof(payload)
    };
    DescriptorMessage control{};
    struct msghdr message
    {
    };
    message.msg_iov = &part;
    message.msg_iovlen = 1U;
    message.msg_control = control.buffer.data();
    message.msg_controllen = control.buffer.size();
    auto* const header = CMSG_FIRSTHDR(&message);
    header->cmsg_level = SOL_SOCKET;
    header->cmsg_type = SCM_RIGHTS;
    header->cmsg_len = CMSG_LEN(sizeof(int));
    const int memory_fd = memory.Get();
    (void)std::memcpy(CMSG_DATA(header), &memory_fd, sizeof(memory_fd));

    // Learning note: placement new starts the lifetime of the C++ objects in the raw memory. The Master must
    // not do it again, or it would reset a box that is already in use.
    const int socket_fd = socket.Get();
    auto channel = std::make_unique<Channel>(std::move(socket), memory_fd);
    new (&channel->Ping()) Mailbox{};
    new (&channel->Pong()) Mailbox{};
    if (::sendmsg(socket_fd, &message, MSG_NOSIGNAL) != 1)
    {
        Die("Sending the shared memory to the Master");
    }
    return channel;
}

// Master: connect as soon as the Reflector is there, and receive the shared memory from it.
std::unique_ptr<Channel> ConnectToReflector()
{
    const auto rendezvous = RendezvousAddress();
    const auto deadline = Clock::now() + kConnectTimeout;
    FileDescriptor socket{::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0)};
    while (::connect(
               socket.Get(), reinterpret_cast<const struct sockaddr*>(&rendezvous.address), rendezvous.length) != 0)
    {
        if (Clock::now() > deadline)
        {
            Die("Connecting to the Reflector (is it running?)");
        }
        std::this_thread::sleep_for(kConnectRetryInterval);
    }

    char payload{0};
    struct iovec part
    {
        &payload, sizeof(payload)
    };
    DescriptorMessage control{};
    struct msghdr message
    {
    };
    message.msg_iov = &part;
    message.msg_iovlen = 1U;
    message.msg_control = control.buffer.data();
    message.msg_controllen = control.buffer.size();
    const auto* const header = (::recvmsg(socket.Get(), &message, MSG_CMSG_CLOEXEC) == 1) ? CMSG_FIRSTHDR(&message)
                                                                                        : nullptr;
    if (header == nullptr || header->cmsg_type != SCM_RIGHTS)
    {
        Die("Receiving the shared memory from the Reflector");
    }
    int memory_fd{-1};
    (void)std::memcpy(&memory_fd, CMSG_DATA(header), sizeof(memory_fd));
    const FileDescriptor memory{memory_fd};
    return std::make_unique<Channel>(std::move(socket), memory.Get());
}

// ---------------------------------------------------------------------------------------------
// Watchdog
// ---------------------------------------------------------------------------------------------

// Ends the program if the Reflector stops answering. While one of these exists, Reset() has to be called
// at least every kWatchdogSeconds.
//
// Learning note: alarm() asks the kernel for one SIGALRM in the future, and each call replaces the previous
// one. A signal handler may only call a short list of functions. write() and _exit() are on it, std::cerr
// and std::exit() are not.
class Watchdog final
{
  public:
    Watchdog() noexcept
    {
        (void)std::signal(SIGALRM, [](int /*signal*/) {
            constexpr std::string_view kMessage{"The Reflector has stopped answering\n"};
            const auto written = ::write(STDERR_FILENO, kMessage.data(), kMessage.size());
            ::_exit(written < 0 ? 2 : EXIT_FAILURE);
        });
        Reset();
    }
    Watchdog(const Watchdog&) = delete;
    Watchdog& operator=(const Watchdog&) = delete;
    Watchdog(Watchdog&&) = delete;
    Watchdog& operator=(Watchdog&&) = delete;
    ~Watchdog()
    {
        (void)::alarm(0U);
    }

    void Reset() noexcept
    {
        (void)::alarm(kWatchdogSeconds);
    }
};

// ---------------------------------------------------------------------------------------------
// The two sides
// ---------------------------------------------------------------------------------------------

// Answers every ping until the Master says that there is no next one. If the Master crashes, only the socket
// reports it. A Reflector that sleeps on the futex or spins has to be stopped by hand; run_benchmark.sh does it.
void Reflect(Channel& channel) noexcept
{
    auto mechanism = Mechanism::kFutex;
    for (std::uint32_t sequence{1U}; mechanism != Mechanism::kNone; ++sequence)
    {
        if (!channel.Wait(mechanism, channel.Ping(), sequence))
        {
            return;
        }
        const auto ping_received = Clock::now();
        const auto next_mechanism = channel.Ping().next_mechanism;

        auto& pong = channel.Pong();
        pong.ping_received_ns = pingpong::ToNanoseconds(ping_received);
        pong.reflector_cpu = pingpong::CurrentCpu();
        pong.pong_sent_ns = pingpong::ToNanoseconds(Clock::now());
        channel.Publish(mechanism, pong, sequence);
        mechanism = next_mechanism;
    }
}

// Sends the pings and measures.
class Master final
{
  public:
    explicit Master(std::unique_ptr<Channel> channel) : channel_{std::move(channel)} {}
    Master(const Master&) = delete;
    Master& operator=(const Master&) = delete;
    Master(Master&&) = delete;
    Master& operator=(Master&&) = delete;
    // Tells the Reflector that there is no next ping, so that it ends as well.
    ~Master()
    {
        const Watchdog watchdog{};
        (void)Use(Mechanism::kNone);
    }

    // Makes both sides use this mechanism from the next message on. The Reflector sleeps on the current
    // one, so the announcement has to travel with an ordinary, unmeasured ping.
    bool Use(const Mechanism mechanism) noexcept
    {
        if (mechanism == mechanism_)
        {
            return true;
        }
        channel_->Ping().next_mechanism = mechanism;
        const bool answered = RoundTrip().has_value();
        mechanism_ = mechanism;
        return answered;
    }

    // One ping-pong exchange, or nothing if the Reflector has gone.
    std::optional<pingpong::RoundTripRecord> RoundTrip() noexcept
    {
        ++sequence_;
        pingpong::RoundTripRecord record{};
        pingpong::RoundTripTimestamps times{};
        record.sender_cpu = pingpong::CurrentCpu();

        times.ping_sent = Clock::now();
        channel_->Publish(mechanism_, channel_->Ping(), sequence_);
        const auto send_returned = Clock::now();
        auto& pong = channel_->Pong();
        if (!channel_->Wait(mechanism_, pong, sequence_))
        {
            return std::nullopt;
        }
        times.pong_received = Clock::now();

        times.ping_received = pingpong::FromNanoseconds(pong.ping_received_ns);
        times.pong_sent = pingpong::FromNanoseconds(pong.pong_sent_ns);
        if (!times.InOrder())
        {
            return std::nullopt;
        }
        record.reflector_cpu = static_cast<std::uint16_t>(pong.reflector_cpu);
        record.receiver_cpu = pingpong::CurrentCpu();
        record.SetDurations(times, send_returned);
        return record;
    }

  private:
    std::unique_ptr<Channel> channel_;
    Mechanism mechanism_{Mechanism::kFutex};  // both sides start with this one, see Reflect()
    std::uint32_t sequence_{0U};              // number of the last ping
};

// Non-owning. Set by main() before the benchmarks run and cleared before the Master is destroyed.
Master* g_master{nullptr};
bool g_benchmark_failed{false};  // makes the program return an error at the end

// ---------------------------------------------------------------------------------------------
// Benchmarks
// ---------------------------------------------------------------------------------------------

// Gives up on this benchmark. The message appears in the output, and the program returns an error at the end.
void Fail(benchmark::State& state, const char* const message)
{
    g_benchmark_failed = true;
    state.SkipWithError(message);
}

// The loop behind all three benchmarks. The counterpart of RunPingPong() in pingpong_bench.cpp.
void RunBaseline(benchmark::State& state, const Mechanism mechanism)
{
    if (state.max_iterations > pingpong::RoundTripRecorder::kMaxRoundTrips)
    {
        Fail(state, "too many round trips to record, use a shorter --benchmark_min_time");
        return;
    }
    pingpong::RoundTripRecorder recorder{state.max_iterations};

    Watchdog watchdog{};
    if (!g_master->Use(mechanism))
    {
        Fail(state, "the Reflector has gone");
        return;
    }

    const auto wall_start = Clock::now();
    std::uint32_t round_trips{0U};
    for (auto _ : state)
    {
        const auto record = g_master->RoundTrip();
        if (!record.has_value())
        {
            Fail(state, "the Reflector has gone, or does not read the same clock");
            break;
        }
        state.SetIterationTime(std::chrono::duration<double>(std::chrono::nanoseconds{record->round_trip}).count());
        recorder.Add(*record);
        // Not after every round trip, because alarm() is a system call. 65 536 round trips take a second or two.
        if (++round_trips % 65536U == 0U)
        {
            watchdog.Reset();
        }
    }
    recorder.Report(state, 0U, Clock::now() - wall_start);
    state.SetItemsProcessed(state.iterations());
}

// ---------------------------------------------------------------------------------------------
// Command line
// ---------------------------------------------------------------------------------------------

// What this process does.
enum class Role
{
    kBoth,       // Master and Reflector, one thread each
    kMaster,     // sends pings and measures
    kReflector,  // answers pings
};

// The command line. PrintUsage() explains the flags.
struct Options
{
    Role role{Role::kBoth};
    Reception reception{Reception::kHandler};
    std::optional<pingpong::CorePair> cores{};
    std::vector<char*> benchmark_args{};  // everything that is left for Google Benchmark
};

void PrintUsage(const char* const program)
{
    std::cerr << "Usage: " << program << " [options] [Google Benchmark flags]\n"
              << "  --role=both|master|reflector    which side(s) this process plays (default: both)\n"
              << "  --reception=handler|polling     futex and Unix socket, or a spinning reader (default: handler)\n"
              << "  --cores=<master>,<reflector>    pin the two threads of a single process\n";
}

// Picks out the flags of this program and leaves all others to Google Benchmark. If the command line makes no sense,
// it explains the first problem on stderr and returns nothing.
std::optional<Options> ParseOptions(const int argc, char** const argv)
{
    Options options{};
    options.benchmark_args.push_back(argv[0]);
    for (int index = 1; index < argc; ++index)
    {
        const std::string_view argument{argv[index]};
        bool valid{true};
        if (const auto role = pingpong::FlagValue(argument, "--role"))
        {
            valid = (*role == "both" || *role == "master" || *role == "reflector");
            options.role = (*role == "master")      ? Role::kMaster
                           : (*role == "reflector") ? Role::kReflector
                                                    : Role::kBoth;
        }
        else if (const auto reception_text = pingpong::FlagValue(argument, "--reception"))
        {
            const auto reception = pingpong::ParseReception(*reception_text);
            valid = reception.has_value();
            options.reception = reception.value_or(Reception::kHandler);
        }
        else if (const auto cores = pingpong::FlagValue(argument, "--cores"))
        {
            options.cores = pingpong::ParseCores(*cores);
            valid = options.cores.has_value();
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
    if (options.cores.has_value() && options.role != Role::kBoth)
    {
        std::cerr << "--cores pins the two threads of --role=both. For two processes use taskset\n";
        return std::nullopt;
    }
    return options;
}

}  // namespace

int main(int argc, char** argv)
{
    auto parsed = ParseOptions(argc, argv);
    if (!parsed.has_value())
    {
        PrintUsage(argv[0]);
        return EXIT_FAILURE;
    }
    auto& options = *parsed;
    pingpong::LockMemory();

    // A Reflector process needs nothing else.
    if (options.role == Role::kReflector)
    {
        const auto listener = ListenForMaster();
        std::cout << "Reflector ready. Ends together with the Master." << std::endl;
        Reflect(*AcceptMaster(listener));
        return EXIT_SUCCESS;
    }

    // Google Benchmark gets an argc and argv of its own, with the flags that ParseOptions() has left over.
    auto benchmark_argc = static_cast<int>(options.benchmark_args.size());
    options.benchmark_args.push_back(nullptr);
    benchmark::Initialize(&benchmark_argc, options.benchmark_args.data());
    if (benchmark::ReportUnrecognizedArguments(benchmark_argc, options.benchmark_args.data()))
    {
        PrintUsage(argv[0]);
        return EXIT_FAILURE;
    }

    // Registered here and not with the BENCHMARK macro, because which ones run depends on --reception.
    const auto add_benchmark = [](const char* const name, const Mechanism mechanism) {
        benchmark::RegisterBenchmark(name, RunBaseline, mechanism)
            ->UseManualTime()
            ->MinWarmUpTime(0.1)
            ->Unit(benchmark::kMicrosecond);
    };
    if (options.reception == Reception::kPolling)
    {
        add_benchmark("BM_Baseline_Spin", Mechanism::kSpin);
    }
    else
    {
        add_benchmark("BM_Baseline_Futex", Mechanism::kFutex);
        add_benchmark("BM_Baseline_UnixSocket", Mechanism::kUnixSocket);
    }

    // Goes into the "context" block at the top of the result file.
    benchmark::AddCustomContext("transport", "none (baseline without mw::com)");
    benchmark::AddCustomContext("topology", options.role == Role::kBoth ? "single process" : "two processes");
    benchmark::AddCustomContext("reception", pingpong::Name(options.reception));
    pingpong::AddEnvironmentContext();

    // In one process the Reflector is a thread. It runs exactly the same code as in two, so that the only
    // difference between the topologies is the process boundary.
    std::thread reflector{};
    if (options.role == Role::kBoth)
    {
        reflector = std::thread{[listener = ListenForMaster(), cores = options.cores]() {
            if (cores.has_value() && !pingpong::PinThisThread(cores->reflector))
            {
                std::exit(EXIT_FAILURE);
            }
            Reflect(*AcceptMaster(listener));
        }};
        if (options.cores.has_value() && !pingpong::PinThisThread(options.cores->master))
        {
            std::exit(EXIT_FAILURE);
        }
    }

    std::size_t benchmarks_run{0U};
    {
        // The braces end the life of the Master, and with it the Reflector, before the thread is joined below.
        Master master{ConnectToReflector()};
        g_master = &master;
        benchmarks_run = benchmark::RunSpecifiedBenchmarks();
        g_master = nullptr;
    }
    benchmark::Shutdown();
    if (reflector.joinable())
    {
        reflector.join();
    }
    return (benchmarks_run > 0U && !g_benchmark_failed) ? EXIT_SUCCESS : EXIT_FAILURE;
}
