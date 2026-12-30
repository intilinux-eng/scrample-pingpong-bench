# 03 Benchmark design: decisions and the mistakes they avoid

Each section is one decision in `src/benchmark/`, the reason for it, and what the numbers would mean without it. Times
come from the [published run](results-log.md) of 2026-12-30.

## 1. One slot type sized for the largest payload

`mw::com` event types are fixed at compile time, so a payload cannot be resized per iteration.
The payload is a 10 MiB buffer with a `payload_size` field, and each run uses the first N bytes.

The alternative is one type per size, which needs one event (and one manifest entry) per size. It
measures the same thing, because the transport passes a slot reference in either case, and costs
seven times the configuration.

## 2. Three tests, because "echo the same data" is not O(1)

The obvious plan is a single ping-pong where the Reflector sends the same data back. But a received
sample cannot be re-published on another event, so sending it back means copying N bytes. That copy
would make the round trip linear in N and say nothing about the middleware.

- `BM_PingPong_NoFill` times `Send(ping)` until the pong arrives. The payload bytes are never
  written and the Reflector echoes the header only.
- `BM_PingPong` is the same, but the Master writes N payload bytes just before the timed region.
- `BM_PingPong_FullEcho` times allocate, fill, send, until the pong arrives. The Reflector copies
  all N bytes.

The first is the measurement of the transport. The other two are controls that show what it leaves
out. Section 12 shows why even writing the payload *before* the clock starts makes a difference.

## 3. Where the timestamps are taken

```mermaid
sequenceDiagram
    participant M as Master (benchmark thread)
    participant R as Reflector (mw::com receive handler)
    M->>M: Allocate() slot in shared memory, write payload
    Note over M: t0 = steady_clock::now()
    M->>R: Send(ping) on Topic_A
    Note over R: t1, the Reflector holds the ping
    R->>R: Allocate() slot, copy header (or whole payload)
    Note over R: t2
    R->>M: Send(pong) on Topic_B
    Note over M: t3, the Master holds the pong
    M->>M: ping = t1 - t0, pong = t3 - t2, RTT = t3 - t0
```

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
The start of the receive handler would be an earlier point to stop the clock, but with polling there is no handler,
and the two modes could not be compared.

## 4. `steady_clock`, not `high_resolution_clock`

In libstdc++ `high_resolution_clock` is an alias for `system_clock`, which NTP may adjust mid-run.
`steady_clock` is `CLOCK_MONOTONIC` and is read without a system call.

## 5. Manual timing in Google Benchmark

The benchmarks use `UseManualTime()` and report the measured round-trip time through
`SetIterationTime()`. The default would time the whole loop body, including the payload fill and the
bookkeeping. Per-iteration samples go into a vector that is reserved before the loop, so recording a
sample never allocates.

## 6. Each leg is measured, not RTT / 2

It is tempting to report half the round trip as the one-way latency, percentiles included. That is
wrong twice. The two directions need not cost the same: in `BM_PingPong_FullEcho` they obviously do not,
and in one process even the plain transfer is asymmetric (section 14). And half of the 99th percentile of
a sum is not the 99th percentile of its parts. A round trip is slow when either leg is, so nothing supports
"99 % of the messages arrive within RTT-p99 / 2".

So the Reflector writes t1 and t2 into the pong. `steady_clock` is `CLOCK_MONOTONIC`, one clock for the
whole machine, so times taken in two processes can be subtracted:

- ping = t1 − t0
- turnaround = t2 − t1, the Reflector's own work: allocate, write the header, copy in the full echo
- pong = t3 − t2

This relies on both CPUs reading the same time. On ARM64 all CPUs read one system counter. On x86 each has its own, and
the kernel checks at boot that they agree and falls back to a slower clock if they do not. The result file records which
clock is in use (`clocksource`). The benchmark also checks every round trip: if a message seems to arrive before it was
sent, it stops with an error. That would happen between containers with separate time namespaces.

## 7. What "jitter" means here

The standard deviation of the round trip, and its maximum. The percentiles (p50, p99, p99.9) usually say
more than either. On a machine without core isolation the maximum is dominated by scheduler preemption,
not by the middleware.

A percentile is reported only if at least ten samples lie beyond it: 1 000 samples for a p99, 10 000 for
a p99.9. The full echo of 10 MiB takes most of a millisecond, so half a second has less than a thousand
samples, and not even one lies beyond the p99.9. A value printed as p99.9 would be the maximum under another
name. To get a real one, measure longer: `--benchmark_min_time=15s`.

When repetitions are combined, the median is right for everything except the extremes. The maximum of a
run is the largest one of all repetitions. The median of five maxima would hide exactly the events that a
real-time system has to survive.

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

A receive handler can overlap with itself. `mw::com` hands notifications to a pool of two worker
threads. In a ping-pong the reply to message k+1 can arrive while the handler for message k is still
returning, so the second worker enters the same handler. Both then call `GetNewSamples()` on the
same proxy event, which is not thread-safe, and a sample goes missing.

The first version of this benchmark had no lock. About half of its runs ended with "timed out waiting for the
pong", and the short ones passed. That pattern, failure in proportion to the number of round trips, points to a race.

This happens only inside one process. A handler for a sample from another process runs on the single
thread that reads mw::com's socket, so it cannot overlap with itself.

Two changes fixed it:

- each handler holds a mutex while it uses the proxy or the skeleton, so access is serialised;
- the Master's handler wakes the benchmark thread only after `GetNewSamples()` has returned. Waking
  it from inside the callback let the next ping go out while the handler was still reading.

The lesson for benchmarks in general: a harness that sends the next message the moment the previous
one is acknowledged is the worst case for this kind of overlap, and finds it quickly.

**A lock has a price of its own.** If the Master's handler still held it while it wakes the benchmark thread, that
thread could take over the CPU at once, and the handler for the next pong would wait for a lock whose owner is not
running. That is rare, but such a wait can take more than a millisecond, enough for the benchmark to report itself as
the worst case of the middleware. So the handler releases the lock first.

The Reflector can still wait for its lock now and then. It answers from inside the callback, and while one call is still
on its way out of `Send()`, the next one must not start another. That wait is part of the ping leg. It stays, because
every application that replies in its handler has it.

## 12. Writing the payload slows down the transfer that follows

In `BM_PingPong` the fill happens before the clock starts, so one would expect it not to count. It does. The
middleware copies nothing there, but writing megabytes pushes its code and bookkeeping out of the CPU caches, and
the timed transfer then runs cold. `BM_PingPong_NoFill` leaves the payload bytes untouched and shows the transfer on
its own.

Median round trip in µs, two processes that sleep, S-CORE v1.0.0, median of all machines:

| Payload | `BM_PingPong_NoFill` | `BM_PingPong` | `BM_PingPong_FullEcho` |
|---|---|---|---|
| 64 B | 22.7 | 23.1 | 23.6 |
| 512 B | 22.8 | 23.0 | 23.6 |
| 4 KiB | 22.9 | 23.0 | 23.5 |
| 32 KiB | 23.0 | 22.9 | 25.3 |
| 256 KiB | 23.2 | 24.7 | 45.3 |
| 2 MiB | 23.0 | 26.0 | 135 |
| 10 MiB | 22.9 | 29.0 | 633 |

What this shows:

- the transfer itself does not depend on the payload size, across a range of 160 000 to 1;
- producing a big payload makes the next transfer slower, by a quarter at 10 MiB. That is a property of the machine, not of
  the middleware. It starts at 256 KiB, although each core has an L2 cache of 1 MiB. That fits: `Allocate()` takes the oldest
  of five slots, so the Master writes to 1.25 MiB of memory in turn;
- copying dominates everything from a few hundred kilobytes on.

## 13. How much of it is the kernel

A round trip of 23 µs says little about the middleware by itself. Putting a thread to sleep and waking it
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

It turned out to matter. In one process that sleeps, the ping changes the CPU in more than 99 % of the round trips, but the pong
in less than 1 %, on every machine of the published run. Recording thread ids instead of CPUs
showed why: the worker thread that sends the pong finishes its handler, looks into the queue, and finds the
notification it has just put there, while the second worker is still waking up. So it serves itself. One
process needs one thread wake-up per round trip, two processes need two. That alone could explain most of
the gap between one process and two, without any cost of the process boundary as such.

On isolated cores it can get much worse. [04](04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)
has the details.

## 15. Polling needs its own mode, not only its own loop

With `--reception=polling` both sides call `GetNewSamples()` in a loop instead of registering a receive
handler. Three details decide whether that measures what it should:

- **No handler may be registered anywhere.** `Send()` skips the notification only if no subscriber has one
  (since `score_communication` 0.6.0; 0.1.1 always runs the notification code). One forgotten handler and
  every message still pays for a system call.
- **Each side needs a CPU to itself.** Two polling threads on one CPU take turns in time slices of
  milliseconds, so a round trip takes milliseconds too. With the normal scheduler on isolated cores that is what
  happens ([04](04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)). In one process the program
  therefore pins its two threads (`--cores`).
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

Processor, kernel, scheduler, isolated CPUs, clock source, compiler and locked memory are read by the program
and written into the result file. The script adds the S-CORE versions and the commit. A number whose setup is known
only from memory cannot be compared with anything, and nobody can check it.

The raw files are published for the same reason, in `site/data/raw/`, without the host name and the path of the
executable. Every number on the results page and in the results log is calculated from them.

## 18. Nothing else on the measured CPU

While the handlers do the work, the Reflector's main thread has nothing to do but wait for Ctrl+C. A loop that looks
every 100 ms would interrupt the very core that is being measured ten times per second. So it sleeps in `sem_wait()`
until the signal handler posts the semaphore.

## Open questions and next experiments

- **ASIL-B instances** with their extra control segment.
- **Histogram export** of the raw samples, not only the summary counters. It would also allow a p99.9 over
  all repetitions together.
- **Cross-check against upstream.** The communication repository has its own
  `score/mw/com/performance_benchmarks`; comparing methods and results would validate both.
- **The worst case.** It needs a computer that nobody else uses, set up as in [04](04-linux-realtime-tuning.md), and hours
  of measuring. The [published runs](results-log.md) cannot show it.
