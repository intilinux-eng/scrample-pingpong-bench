# Ping-pong benchmark for score::mw::com

[![build](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml/badge.svg)](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml)

How long does a message take from one program to another with `score::mw::com`? That is the IPC middleware of
[Eclipse S-CORE](https://github.com/eclipse-score), an open-source platform for car computers. It works through shared
memory, so in theory a message of 10 MiB takes as long as one of 64 bytes: the data is never copied, only a reference to it
is handed over.

This repository measures whether that holds, compares the S-CORE releases with each other, and explains what comes out. The
**[results page](https://intilinux-eng.github.io/scrample-pingpong-bench/)** does it step by step, with charts.

## Results

| Round trip | v0.5.0-alpha | v0.10.0 | v1.0.0 | change to v1.0.0 | without mw::com |
|---|---|---|---|---|---|
| One process, sleeping | 18.4 µs | 17.2 µs | 16.8 µs | −11.1 … −5.7 % | 14.0 µs |
| Two processes, sleeping | 24.7 µs | 23.2 µs | 23.5 µs | −11.9 … −2.6 % | 18.7 µs |
| Two processes, polling | 2.29 µs | 1.10 µs | 1.04 µs | −56.1 … −53.5 % | 0.31 µs |

The times are for a round trip, there and back, measured on 30 December 2026 on six machines at once. They are medians: half
of the round trips were faster. The change is the smallest and the largest one of the six machines. "Sleeping" means that a
program does nothing until Linux wakes it up. "Polling" means that it looks for a new message all the time. The last column is
the same exchange without mw::com, with nothing but what Linux offers.

In plain words:

- **A big message takes as long as a small one.** From 64 B to 10 MiB the time changes by less than 1 %. mw::com does not
  send the data, it only says where in the shared memory it is.
- **Waking up takes longer than the message.** Two processes that sleep need more than 20 times as long as two that poll.
  Most of that is Linux, which has to wake up a program twice for every round trip. mw::com adds a few microseconds.
- **The releases got faster, most of all with v0.10.0.** A round trip is 1.2 to 1.6 µs shorter than with v0.5.0-alpha. That
  is more than half of the time when polling, and 7 to 8 % when sleeping. The step from v0.10.0 to v1.0.0 is small: 6 % when
  polling, 2 % in one process that sleeps, and in two no difference was shown.

How far can you trust this? The *differences* between the releases are solid: they took turns on the same machine, twelve
rounds long, and six machines show the same picture. The *times in microseconds* are only a rough guide, because these are
virtual machines that share a computer with others. They say nothing about the worst case.

**All published numbers are made in the same way.** One [script](tools/measure.sh) measures everything, one
[workflow](.github/workflows/measure.yml) runs it on GitHub's ARM64 machines, and only machines with the same processor, an
Arm Neoverse N2, take part. Anyone can repeat it with a few clicks and at no cost.
[docs/06](docs/06-comparing-releases.md) explains the method, and the [results log](docs/results-log.md) has the details of
every published run.

## How it works

The Master sends a "ping", the Reflector answers with a "pong", and the Master measures how long the round trip took. Both
sides note the time when they send and when they receive, so each direction is measured on its own as well.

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

There are three tests. Each one runs with payloads of 64 B, 512 B, 4 KiB, 32 KiB, 256 KiB, 2 MiB and 10 MiB:

| Test | What it does | What to expect |
|---|---|---|
| `BM_PingPong_NoFill` | sends the message without writing the payload | the same time for every size |
| `BM_PingPong` | writes the payload, then sends it; only the sending is timed | the same time, until the payload no longer fits in the CPU cache |
| `BM_PingPong_FullEcho` | writes the payload, and the Reflector copies all of it back; everything is timed | the time grows with the size |

The first test measures the middleware alone. The other two show what happens around it in a real program: writing a big
payload pushes other data out of the CPU cache, and copying costs time for every byte.
[docs/03](docs/03-benchmark-design.md) explains why one test isn't enough.

Each test can run in several ways. These words mean the same everywhere in this repository:

| Choice | Option of the program | Setting of the script |
|---|---|---|
| **One process or two.** Two is the real case: the message goes from one program to another | `--role` | `BENCH_MODE=single`, `split` |
| **Sleeping or polling.** Sleep until mw::com calls the receive handler, or call `GetNewSamples()` in a loop. Polling is much faster, but it keeps a CPU busy all the time | `--reception=handler`, `polling` | `BENCH_RECEPTION=handler`, `polling` |
| **More subscribers.** They receive every ping and answer nothing, to see what fan-out costs | `--listeners`, `--role=listener` | `BENCH_LISTENERS` |

A second program, `ipc_baseline_bench`, runs the same ping-pong **without** mw::com: with a futex, with a Unix domain socket,
and with both sides polling one variable. It shows how much of a round trip is the kernel waking up a thread, which every
middleware has to pay for if the receiver sleeps. What is left is what mw::com adds.

## Try it

It builds and runs on Linux, x86-64 or ARM64. On Windows use WSL 2:
[docs/windows-wsl2.md](docs/windows-wsl2.md) goes through it step by step, with VS Code.

Install the tools:

```bash
sudo apt update && sudo apt install -y build-essential git util-linux python3
sudo curl -fsSL -o /usr/local/bin/bazel \
  https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64   # ARM64: bazelisk-linux-arm64
sudo chmod +x /usr/local/bin/bazel
```

This `bazel` is really Bazelisk. It reads `.bazelversion` and downloads the right Bazel the first time you use it.

Build and run:

```bash
git clone https://github.com/intilinux-eng/scrample-pingpong-bench.git
cd scrample-pingpong-bench
bazel run --config=host -c opt //src/benchmark:score_pingpong_bench -- \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json \
  --benchmark_min_time=0.1s
```

The first build downloads and compiles a good part of S-CORE, so it takes several minutes. After that, builds are quick.
Always use `--config=host`: it sets flags that the S-CORE modules need, and without it the build fails. The program prints one
line for each test and payload size. If it gets to the end without an error, everything works.

The code builds against S-CORE v1.0.0 (`score_communication` 0.7.0, `score_baselibs` 0.3.0). It is tested with GCC 13 on
Ubuntu 24.04, by the CI on both architectures, and with GCC 15 on Ubuntu 26.10.

### With real-time settings

```bash
src/benchmark/run_benchmark.sh                                          # one process, sleeping
BENCH_MODE=split src/benchmark/run_benchmark.sh                         # two processes, sleeping
BENCH_MODE=split BENCH_RECEPTION=polling src/benchmark/run_benchmark.sh # two processes, polling
BENCH_MODE=split BENCH_LISTENERS=3 src/benchmark/run_benchmark.sh       # three more subscribers
BENCH_MODE=split BENCH_TOOL=baseline src/benchmark/run_benchmark.sh     # without mw::com
```

The script pins the benchmark to CPUs 2 and 3 and gives it real-time priority. For that it asks for your sudo password once, to
raise its own limits. Neither the build nor the benchmark runs as root. It also warns if something on the machine would spoil
the numbers, and [docs/04](docs/04-linux-realtime-tuning.md) says what to do about it.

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

## Reading the output

Each line is one test at one payload size. `Time` is the average round trip. The label at the end of the line says where the
threads ran: `cpus 2 > 3 > 2` means that the Master sent from CPU 2, the Reflector answered on CPU 3, and the pong arrived on
CPU 2. If all three are the same, no message went from core to core
([docs/04](docs/04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)).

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

## What's in the repository

```text
src/benchmark/                  the benchmark, in C++
  pingpong_bench.cpp            Master, Reflector, tests. With comments for readers who are new to C++ or IPC
  ipc_baseline_bench.cpp        the same exchange without mw::com
  round_trip_report.h           the four timestamps of a round trip, and the counters made from them
  latency_stats.h               percentiles, and when there are too few samples for one (with a test)
  linux_environment.h           memory locking, pinning, description of the machine
  command_line.h                options that both programs have
  etc/                          mw::com configuration, for one subscriber and for several
  run_benchmark.sh              builds and runs one measurement with real-time settings
tools/
  measure.sh                    measures everything that is published
  ab.py                         measures S-CORE releases in turns and compares them (ab_versions.txt lists them)
  summarise_results.py          makes tables from result files
  results_page.py               makes the data of the results page from the raw files
docs/                           notes, see below
site/                           the results page, published on GitHub Pages
site/data/raw/                  the raw files behind the published numbers
.github/workflows/              build and test, measure, publish the page
```

`pingpong_bench.cpp` has a suggested reading order at the top. Look for the comments that start with "Learning note".

| Note | What it covers |
|---|---|
| [01 Zero-copy IPC](docs/01-zero-copy-ipc.md) | why a zero-copy transfer doesn't depend on the size, what still does, and how `mw::com` does it |
| [02 mw::com API cheat sheet](docs/02-mw-com-api-cheatsheet.md) | the calls the benchmark uses, next to their `ara::com` names, and what changed between releases |
| [03 Benchmark design](docs/03-benchmark-design.md) | every measurement decision, and the mistake it avoids |
| [04 Linux real-time tuning](docs/04-linux-realtime-tuning.md) | core isolation, `SCHED_FIFO`, memory locking, and how to check each one |
| [05 LoLa internals](docs/05-lola-internals.md) | how S-CORE's shared-memory binding moves a sample without copying it, and what is special about it |
| [06 Comparing releases](docs/06-comparing-releases.md) | how the published numbers are made, and how to tell a real difference from noise |
| [Results log](docs/results-log.md) | every published run, with what you need to know to trust it |
| [Changelog](CHANGELOG.md) | what changed in this repository, and what comes next |

## Known issues

- **`/dev/shm`.** The benchmark needs about 100 MiB there (5 slots × 10 MiB × 2 topics), and 150 MiB with more subscribers.
  Docker's default is 64 MiB.
- **Files that stay in `/dev/shm` after a run.** That's on purpose: LoLa only deletes the shared memory of a topic when no
  reader is connected any more, so that a reader can carry on, or recover after a crash. After a run with two processes it's
  Topic_A (`lola-*-0000000000006433-*`), after one process Topic_B (`lola-*-0000000000006434-*`). The next run replaces them.
  [docs/05](docs/05-lola-internals.md#built-to-survive-crashes) explains why. Only files of another user are in the way, for
  example of root ("Unable to offer ..."). `run_benchmark.sh` removes them.
- **After a crash, the next run with more subscribers fails once** with "no pong received during the handshake", and the one
  after that works. The subscribers start first and find what the crashed Master has left behind. From then on they are fine,
  but the Reflector is never notified. It happens with all three S-CORE releases, and the cause is not known yet.
- **A segmentation fault of the Master after the Reflector has crashed.** That is Google Benchmark 1.9.5, which does not expect
  that all measurements of a test fail. The first error message is the one to look at.
- **`--role=listener` by hand** needs a manifest with its own `"applicationID"` for each process. Otherwise mw::com takes it for
  a restart of the Reflector, and one of the two aborts. `run_benchmark.sh` takes care of it;
  [docs/02](docs/02-mw-com-api-cheatsheet.md) explains it.
- **Two messages that you can ignore:** `mw::log initialization error: ... No logging configuration files could be found` at the
  start (then `mw::log` prints to the console), and `Sending UnregisterEventNotificationMessage ... failed` from the Reflector
  when the Master has already ended.

## Using it in a fork of scrample

[eclipse-score/scrample](https://github.com/eclipse-score/scrample) is the sample application of S-CORE, and this benchmark
follows its structure. `src/benchmark/` doesn't depend on anything else in this repository. Copy it into a fork and add this
line to the `MODULE.bazel` there:

```starlark
bazel_dep(name = "google_benchmark", version = "1.9.5", repo_name = "com_github_google_benchmark")
```

## License

Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
