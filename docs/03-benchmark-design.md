# 03 Benchmark design: decisions and the mistakes they avoid

Each section is one decision in `src/benchmark/`, the reason for it, and what the numbers would have
meant without it.

## 1. One slot type sized for the largest payload

`mw::com` event types are fixed at compile time, so a payload cannot be resized per iteration.
The payload is a 10 MiB buffer with a `payload_size` field, and each run uses the first N bytes.

The alternative is one type per size, which needs one event (and one manifest entry) per size. It
measures the same thing, because the transport passes a slot reference in either case, and costs
seven times the configuration.

## 2. Three benchmarks, because "echo the same data" is not O(1)

The original plan was a single ping-pong where the Reflector sends the same data back. A received
sample cannot be re-published on another event, so sending it back means copying N bytes. That copy
would make the round trip linear in N and say nothing about the middleware.

- `BM_PingPong_NoFill` times `Send(ping)` until the pong arrives. The payload bytes are never
  written and the Reflector echoes the header only.
- `BM_PingPong` is the same, but the Master writes N payload bytes just before the timed region.
- `BM_PingPong_FullEcho` times allocate, fill, send, until the pong arrives. The Reflector copies
  all N bytes.

The first is the measurement of the transport. The other two are controls that show what it leaves
out. The no-fill variant was added after the first results; section 12 has the reason.

## 3. Where the timestamps are taken

Four per round trip, all read from the same clock:

- **t0:** in the Master, immediately before `Send(ping)`, after the payload has been written. Writing
  N bytes is the application's work, not the transport's.
- **t1:** in the Reflector, when `GetNewSamples()` hands over the ping.
- **t2:** in the Reflector, immediately before `Send(pong)`.
- **t3:** in the Master, when `GetNewSamples()` hands over the pong, and before the benchmark thread is
  woken through the condition variable. Waking the benchmark thread is harness overhead.

A message has arrived when the application holds the sample and could read it. That includes the
notification, the thread wake-up and one `GetNewSamples()` call: all of it is real latency for an
application. In one process it can also include a short wait for the previous handler call (section 11).

Until December 2026 the clock stopped a little earlier, when the Master's receive handler started. With
polling there is no handler, so that point does not exist there. Moving it made round trips about 2 %
longer in a comparison of the two versions of the benchmark in a virtual machine. Numbers from before
and after the change should not be compared at that precision.

## 4. `steady_clock`, not `high_resolution_clock`

In libstdc++ `high_resolution_clock` is an alias for `system_clock`, which NTP may adjust mid-run.
`steady_clock` is `CLOCK_MONOTONIC` and is read without a system call.

## 5. Manual timing in Google Benchmark

The benchmarks use `UseManualTime()` and report the measured round-trip time through
`SetIterationTime()`. The default would time the whole loop body, including the payload fill and the
bookkeeping. Per-iteration samples go into a vector that is reserved before the loop, so recording a
sample never allocates.

## 6. Each leg is measured, not RTT / 2

The first version reported half the round trip as the one-way latency, percentiles included. That is
wrong twice. The two directions need not cost the same: in `BM_PingPong_FullEcho` they obviously do not,
and in one process even the plain transfer is asymmetric (section 14). And half of the 99th percentile of
a sum is not the 99th percentile of its parts. A round trip is slow when either leg is, so "99 % of the
messages arrive within RTT-p99 / 2" was a claim that nothing supported.

Now the Reflector writes t1 and t2 into the pong. `steady_clock` is `CLOCK_MONOTONIC`, one clock for the
whole machine, so times taken in two processes can be subtracted:

- ping = t1 − t0
- turnaround = t2 − t1, the Reflector's own work: allocate, write the header, copy in the full echo
- pong = t3 − t2

This relies on both CPUs reading the same time. On x86 the kernel checks at boot that their counters agree
and falls back to a slower clock if they do not; the result file records which one is in use
(`clocksource`). The benchmark also checks every round trip: if a message seems to arrive before it was
sent, it stops with an error. That would happen between containers with separate time namespaces.

## 7. What "jitter" means here

The standard deviation of the round trip, and its maximum. The percentiles (p50, p99, p99.9) usually say
more than either. On a machine without core isolation the maximum is dominated by scheduler preemption,
not by the middleware.

A percentile is reported only if at least ten samples lie beyond it: 1 000 samples for a p99, 10 000 for
a p99.9. The full echo of 10 MiB takes a millisecond, so a repetition of half a second has about 600
samples, and less than one lies beyond the p99.9. The value printed as p99.9 was the maximum under another
name. To get a real one, measure longer: `--benchmark_min_time=15s`.

When repetitions are combined, the median is right for everything except the extremes. The maximum of a
run is the largest one of all repetitions. Publishing the median of five maxima, as the results page did at
first, hides exactly the events that a real-time system has to survive.

## 8. Throughput is closed-loop

One message is in flight at a time, so messages per second is 1 / RTT. This is the right figure for
request-reply traffic and the wrong one for streaming. A streaming test would send without waiting
and count what arrives.

## 9. Start-up handshake

A ping sent before the Reflector has subscribed is lost. The Master therefore repeats a small ping
until one comes back, and only then starts measuring. Both sides offer their service first and
connect second, so the start order of the two processes does not matter.

## 10. Memory locking only when it is safe

`mlockall(MCL_CURRENT | MCL_FUTURE)` keeps page faults out of the measurement. With a finite
`RLIMIT_MEMLOCK` it can succeed while the process is small and then make later shared-memory
mappings fail. The benchmark locks memory only as root or with an unlimited limit, and says so when
it does not.

## 11. Handlers take a lock, and the wake-up comes last

The first version did all its work in the receive handlers without a lock, on the assumption that
a handler for one event never runs twice at once. The first CI run disproved it: about half of the
benchmark runs ended with "timed out waiting for the pong", and the short ones (few iterations)
passed. That pattern, failure in proportion to the number of round trips, points to a race.

The cause is in the middleware's dispatch. `mw::com` hands notifications to a pool of two worker
threads. In a ping-pong the reply to message k+1 can arrive while the handler for message k is still
returning, so the second worker enters the same handler. Both then call `GetNewSamples()` on the
same proxy event, which is not thread-safe, and a sample goes missing.

This happens only inside one process. A handler for a sample from another process runs on the single
thread that reads mw::com's socket, so it cannot overlap with itself.

Two changes fixed it:

- each handler holds a mutex while it uses the proxy or the skeleton, so access is serialised;
- the Master's handler wakes the benchmark thread only after `GetNewSamples()` has returned. Waking
  it from inside the callback let the next ping go out while the handler was still reading.

The lesson for benchmarks in general: a harness that sends the next message the moment the previous
one is acknowledged is the worst case for this kind of overlap, and finds it quickly.

**The lock had a price of its own.** The Master's handler used to hold it until the end, so also while it
woke the benchmark thread. That thread could take over the CPU at once, and the handler for the next pong
then waited for a lock whose owner was not running. That is too rare to show in a p99.9, but some of these
waits took more than a millisecond, enough for the benchmark to report itself as the worst case of the
middleware. Now the handler releases the lock first. In a virtual machine, over 1.8 million round trips each,
it waited 124 times before this change and never after it.

The Reflector still waits in up to 3 of 10 000 round trips, for about 5 µs on average with the normal
scheduler. It answers from inside the callback, and while one call is still on its way out of `Send()`, the
next one must not start another. That wait is part of the ping leg. It stays, because every application that
replies in its handler has it.

## 12. Writing the payload slows down the transfer that follows

`BM_PingPong` was meant to be the O(1) measurement: the fill happens before the start timestamp, so
it should not count. The first complete run showed otherwise. The round trip was flat up to 256 KiB
and then rose at 2 MiB and 10 MiB.

The middleware copies nothing in that benchmark, so the suspect was the fill itself: writing
megabytes pushes the middleware's code and bookkeeping out of the CPU caches, and the timed transfer
then runs cold. `BM_PingPong_NoFill` tests that by leaving the payload bytes untouched.

Mean round-trip time in µs from the CI smoke test (GitHub Actions run 42889833328, single process,
2 shared vCPUs at 2.6 GHz, no core isolation, no real-time scheduling):

| Payload | `BM_PingPong_NoFill` | `BM_PingPong` | `BM_PingPong_FullEcho` |
|---|---|---|---|
| 64 B | 16.5 | 13.7 | 15.5 |
| 512 B | 15.8 | 14.7 | 15.2 |
| 4 KiB | 16.4 | 16.1 | 15.4 |
| 32 KiB | 15.9 | 15.8 | 16.8 |
| 256 KiB | 15.2 | 16.7 | 34.8 |
| 2 MiB | 14.7 | 23.8 | 254 |
| 10 MiB | 15.3 | 35.8 | 1156 |
| Fitted complexity | O(1), RMS 4 % | O(log N), RMS 23 % | O(N), RMS 7 % |

The two-process run had the same shape: 17.4 to 23.5 µs with a fitted O(1) for the no-fill variant,
17.7 to 46.0 µs with the fill, and 20.8 to 1269 µs for the full echo.

What this supports, with the caveat that a shared CI runner gives a shape and not a measurement:

- the transfer itself does not depend on the payload size across a range of 160,000 to 1;
- producing a payload larger than the caches makes the next transfer two to three times slower,
  which is a property of the machine, not of the middleware;
- copying dominates everything from a few hundred kilobytes on.

A run on isolated cores should confirm the cache explanation: the rise in `BM_PingPong` ought to
begin where the payload exceeds the L2 cache of that machine.

## 13. How much of it is the kernel

A round trip of 13 µs says little about the middleware by itself. Putting a thread to sleep and waking it
up again costs several microseconds in the kernel, and every solution that lets the receiver sleep pays
that. `ipc_baseline_bench` measures the exchange without mw::com, so that the rest is a subtraction:

| Baseline | The receiver waits | Compare with |
|---|---|---|
| `BM_Baseline_Futex` | on a futex | `BM_PingPong_NoFill` in one process, where mw::com wakes a worker thread through a condition variable |
| `BM_Baseline_UnixSocket` | in `poll()` on a Unix domain socket | `BM_PingPong_NoFill` in two processes |
| `BM_Baseline_Spin` | reading one atomic in a loop | `BM_PingPong_NoFill` with polling |

A baseline is only fair if it does the same kind of work. The socket variant therefore makes the system
calls that LoLa 0.7.0 makes for a notification, which a trace of both programs confirms: one `sendmsg()`
with three parts of 1, 2 and 9 bytes, one `poll()`, two `recvmsg()`. The message itself is a cache line
in shared memory, like LoLa's slot status. Counters, timestamps and command line are the same code.

Two things to keep in mind when subtracting. The baselines wait for one source, while LoLa's thread polls
several file descriptors at once, so a small part of the difference is still kernel. And the threads must
have run on the same CPUs in both programs: compare the `cpus` label first (next section).

## 14. The result says where the threads ran

Pinning a process to two cores does not mean that a message travels between them. The scheduler may put
the sender and the receiver on the same one, and then the benchmark measures a context switch. Nothing in
a latency number shows that.

So every round trip records on which CPU each side ran, and each row of the result shows it: `cpus 2 > 3 >
2` means sender, Reflector, receiver. `ping_cross_cpu_pct` and `pong_cross_cpu_pct` say how many messages
really changed the CPU.

It turned out to matter. In one process, in tests on two virtual machines, the ping nearly always changed
the CPU under `SCHED_FIFO`, but the pong in about 1 % of the cases. Recording thread ids instead of CPUs
showed why: the worker thread that sends the pong finishes its handler, looks into the queue, and finds the
notification it has just put there, while the second worker is still waking up. So it serves itself. One
process needs one thread wake-up per round trip, two processes need two. That alone could explain most of
the gap between the two topologies, without any cost of the process boundary as such.

On isolated cores it can get much worse. [04](04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)
has the details.

## 15. Polling needs its own mode, not only its own loop

With `--reception=polling` both sides call `GetNewSamples()` in a loop instead of registering a receive
handler. Three details decide whether that measures what it should:

- **No handler may be registered anywhere.** `Send()` skips the notification only if no subscriber has one
  (since `score_communication` 0.6.0; 0.1.1 always runs the notification code). One forgotten handler and
  every message still pays for a system call.
- **Each side needs a CPU to itself.** Two spinning threads on one CPU take turns in time slices of
  milliseconds. With the normal scheduler on isolated cores that is what happens: 7 ms per round trip
  instead of 14 µs in an emulated machine. In one process the program therefore pins its two threads
  (`--cores`).
- **Not under `SCHED_FIFO`.** A thread that never sleeps and cannot be preempted starves its CPU, see
  [04](04-linux-realtime-tuning.md#polling-and-sched_fifo). `run_benchmark.sh` uses the normal scheduler for
  polling.

Polling leaves the kernel out completely, so what remains is LoLa's own work in user space. That makes it
the sharpest tool for comparing releases ([06](06-comparing-releases.md)), even for people who would never
poll in a product.

## 16. More subscribers: who is measured?

Additional subscribers (`--listeners` in the Reflector's process, `--role=listener` in their own) receive
every ping and answer nothing. The round trip still belongs to the Reflector, so its place in the queue
decides what the number means. mw::com notifies the handlers of one process in the order in which they
were registered, and other processes in the order of their process ids. The program registers the Reflector
last, and the script starts it last. The round trip is therefore the latency of the **last** subscriber in
line, the worst one.

`send_call_*` shows the other side of it: how long `Send()` keeps the sender busy. Other processes are
notified one after the other inside `Send()`, a system call each. Handlers in the sender's own process
cost it only one hand-over to the worker threads.

Fan-out runs use their own manifest, `mw_com_config_fanout.json`, with 8 subscribers and 10 slots.
`Allocate()` scans all slots, so a comparison between "no listener" and "three listeners" should use that
manifest for both (`BENCH_MANIFEST`).

## 17. The machine describes itself

Kernel, scheduler, isolated CPUs, governor, clock source, compiler and locked memory are read by the program
and written into the result file, the S-CORE versions and the commit are added by the script. Before, all
of this was typed into the results log by hand. A number whose setup is known only from memory cannot be
compared with anything, and nobody can check it.

The raw files are published for the same reason. `tools/summarise_results.py` copies them to
`site/data/raw/`, without the host name and the path of the executable.

## 18. Nothing else on the measured CPU

The Reflector's main thread used to wait for Ctrl+C in a loop that woke up every 100 ms. That is ten
interruptions per second on the very core that is being measured. It now sleeps in `sem_wait()` until the
signal handler posts the semaphore.

## Open questions and next experiments

- **ASIL-B instances** with their extra control segment.
- **Histogram export** of the raw samples, not only the summary counters. It would also allow a p99.9 over
  all repetitions together.
- **Cross-check against upstream.** The communication repository has its own
  `score/mw/com/performance_benchmarks`; comparing methods and results would validate both.
- **An ARM64 board of my own.** The [published results](results-log.md) come from ARM64 machines that GitHub shares
  between many users. They show the differences between the releases, but not the worst case of a machine that is set up
  for real time.
