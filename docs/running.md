# Running the benchmark

What the benchmark can do, how to start it, how to read what it prints, and what can go wrong. The
[README](../README.md#try-it) has the commands to install the tools and to build.

## Tests

Each test runs with payloads of 64 B, 512 B, 4 KiB, 32 KiB, 256 KiB, 2 MiB and 10 MiB:

| Test | What it does | What to expect |
|---|---|---|
| `BM_PingPong_NoFill` | sends the message without writing the payload | the same time for every size |
| `BM_PingPong` | writes the payload, then sends it; only the sending is timed | the same time, until the payload no longer fits in the CPU cache |
| `BM_PingPong_FullEcho` | writes the payload, and the Reflector copies all of it back; everything is timed | the time grows with the size |

The first test measures the middleware alone, and the table in the README is made with it. The other two show what happens
around it in a real program: writing a big payload pushes other data out of the CPU cache, and copying costs time for every
byte. [03](03-benchmark-design.md) explains why one test isn't enough.

Each test can run in several ways. These words mean the same everywhere in this repository:

| Choice | Option of the program | Setting of the script |
|---|---|---|
| **One process or two.** Two is the real case: the message goes from one program to another | `--role` | `BENCH_MODE=single`, `split` |
| **Sleeping or polling.** Sleep until mw::com calls the receive handler, or call `GetNewSamples()` in a loop. Polling is much faster, but it keeps a CPU busy all the time | `--reception=handler`, `polling` | `BENCH_RECEPTION=handler`, `polling` |
| **More subscribers.** They receive every ping and answer nothing, to see what fan-out costs | `--listeners`, `--role=listener` | `BENCH_LISTENERS` |

A second program, `ipc_baseline_bench`, runs the same ping-pong **without** mw::com: with a futex, with a Unix domain socket,
and with both sides polling one variable. It shows how much of a round trip is the kernel waking up a thread, which every
middleware has to pay for if the receiver sleeps. What is left is what mw::com adds.

## With real-time settings

```bash
src/benchmark/run_benchmark.sh                                          # one process, sleeping
BENCH_MODE=split src/benchmark/run_benchmark.sh                         # two processes, sleeping
BENCH_MODE=split BENCH_RECEPTION=polling src/benchmark/run_benchmark.sh # two processes, polling
BENCH_MODE=split BENCH_LISTENERS=3 src/benchmark/run_benchmark.sh       # three more subscribers
BENCH_MODE=split BENCH_TOOL=baseline src/benchmark/run_benchmark.sh     # without mw::com
```

The script builds the benchmark, pins it to CPUs 2 and 3 and gives it real-time priority. For that it asks for your sudo
password once, to raise its own limits. Neither the build nor the benchmark runs as root. It also warns if something on the
machine would spoil the numbers, and [04](04-linux-realtime-tuning.md) says what to do about it.

You can change its settings with environment variables. The script lists a few more at the top.

| Variable | Default | Meaning |
|---|---|---|
| `BENCH_TOOL` | `mwcom` | `mwcom` = through mw::com, `baseline` = the same without it |
| `BENCH_MODE` | `single` | `single` = one process, `split` = two processes |
| `BENCH_RECEPTION` | `handler` | `handler` = sleeping, `polling` = polling |
| `BENCH_LISTENERS` | `0` | more subscribers: up to 4 in one process, up to 7 (a process each) with `split` |
| `BENCH_CORES` | `2,3` | CPU for the Master, CPU for the Reflector |
| `BENCH_SCHED` | `fifo` | `fifo` = `SCHED_FIFO` and locked memory, needs sudo. `other` = the normal scheduler. Polling uses `other` |
| `BENCH_REPS` | `5` | how many times each test is repeated |
| `BENCH_OUT` | `benchmark_results/<tool>_<mode>_<reception>_<time>.json` | where the results go |

Anything else on the command line goes to Google Benchmark, for example `--benchmark_filter='BM_PingPong/'`.

Such numbers are good for trying things out. To compare releases, or to get numbers like the published ones, see
[06](06-comparing-releases.md).

## Reading the output

Each line is one test at one payload size. `Time` is the average round trip. The label at the end of the line says where the
threads ran: `cpus 2 > 3 > 2` means that the Master sent from CPU 2, the Reflector answered on CPU 3, and the pong arrived on
CPU 2. If all three are the same, no message went from core to core
([04](04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)).

At the end of each test, Google Benchmark adds two more lines: `_BigO` is the curve it fitted across the sizes, and `_RMS` says
how well that curve fits (lower is better). For `BM_PingPong_NoFill` you want to see `(1)`, meaning constant time, with a small
RMS. If the RMS is high, ignore the fit and look at the times.

The extra columns:

| Counter | Meaning |
|---|---|
| `rtt_min_ns` … `rtt_max_ns` | round trip: min, mean, p50 (the median), p99, p99.9 (`p999`), max |
| `rtt_stddev_ns` | jitter: standard deviation of the round trip |
| `ping_…`, `pong_…` | each direction on its own: p50, p99, p99.9, max |
| `turnaround_…` | the Reflector's work between receiving the ping and sending the pong |
| `send_call_…` | how long `Send()` kept the Master busy |
| `samples` | round trips behind this line |
| `ping_cross_cpu_pct`, `pong_cross_cpu_pct` | how many messages went to another CPU, in percent |
| `items_per_second` | round trips per second, from the measured round-trip times |
| `bytes_per_second` | payload bytes per second carried by the pings |
| `wall_round_trips_per_sec` | round trips per second by the wall clock, including writing the payload |
| `payload_bytes` | payload size of this line |

A percentile is missing if fewer than ten samples lie beyond it: a p99.9 needs 10 000 samples. Use a longer
`--benchmark_min_time` if you want one for the large payloads.

Only one message is on its way at any time. So "per second" here just means 1 / round trip, not the most that `mw::com` could
push through if you kept sending.

On ARM64 the first line of the output may say `4 X 2000 MHz CPU s`. That is not the clock of the processor. A virtual machine
does not tell it, and Google Benchmark then prints the BogoMIPS value of Linux instead.

## Known issues

- **`/dev/shm`.** The benchmark needs about 100 MiB there (5 slots × 10 MiB × 2 topics), and 150 MiB with more subscribers.
  Docker's default is 64 MiB.
- **Files that stay in `/dev/shm` after a run.** That's on purpose: LoLa only deletes the shared memory of a topic when no
  reader is connected any more, so that a reader can carry on, or recover after a crash. After a run with two processes it's
  Topic_A (`lola-*-0000000000006433-*`), after one process Topic_B (`lola-*-0000000000006434-*`). The next run replaces them.
  [05](05-lola-internals.md#built-to-survive-crashes) explains why. Only files of another user are in the way, for example of
  root ("Unable to offer ..."). `run_benchmark.sh` removes them.
- **After a crash, the next run with more subscribers fails once** with "no pong received during the handshake", and the one
  after that works. The subscribers start first and find what the crashed Master has left behind. From then on they are fine,
  but the Reflector is never notified. It happens with S-CORE v0.5.0-alpha, v0.10.0 and v1.0.0, and the cause is not known yet.
- **A segmentation fault of the Master after the Reflector has crashed.** That is Google Benchmark 1.9.5, which does not expect
  that all measurements of a test fail. The first error message is the one to look at.
- **`--role=listener` by hand** needs a manifest with its own `"applicationID"` for each process. Otherwise mw::com takes it for
  a restart of the Reflector, and one of the two aborts. `run_benchmark.sh` takes care of it;
  [02](02-mw-com-api-cheatsheet.md) explains it.
- **Two messages that you can ignore:** `mw::log initialization error: ... No logging configuration files could be found` at the
  start (then `mw::log` prints to the console), and `Sending UnregisterEventNotificationMessage ... failed` from the Reflector
  when the Master has already ended.

## Versions

`MODULE.bazel` has the newest release of `score_communication` that was measured. The code also builds against the older ones in
[`tools/ab_versions.txt`](../tools/ab_versions.txt), which names the S-CORE releases too. It is tested with GCC 13 on
Ubuntu 24.04, by the CI on x86-64 and ARM64, and with GCC 15 on Ubuntu 26.10. Always build with `--config=host`: it sets flags
that the S-CORE modules need, and without it the build fails.

## In a fork of scrample

[eclipse-score/scrample](https://github.com/eclipse-score/scrample) is the sample application of S-CORE, and this benchmark
follows its structure. `src/benchmark/` doesn't depend on anything else in this repository. Copy it into a fork and add this
line to the `MODULE.bazel` there:

```starlark
bazel_dep(name = "google_benchmark", version = "1.9.5", repo_name = "com_github_google_benchmark")
```
