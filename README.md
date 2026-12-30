# Ping-pong benchmark for score::mw::com

[![build](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml/badge.svg)](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml)

This repository measures how fast `score::mw::com` gets a message from one program to another.
`score::mw::com` is the IPC middleware of [Eclipse S-CORE](https://github.com/eclipse-score). It
works through shared memory, so in theory a 10 MiB message costs the same as a 64-byte one: the
data is never copied, only a reference to it is handed over. I wanted to check whether that holds,
and to learn how the middleware works along the way.

There are three parts:

- the benchmark, in `src/benchmark/` (C++, built with Bazel and Google Benchmark), and next to it a second
  one that runs the same exchange without the middleware;
- tools, in `tools/`: compare S-CORE releases with confidence intervals, turn results into tables;
- my notes, in `docs/`: zero-copy IPC, the `mw::com` API, benchmark design and Linux real-time tuning.

## Where things stand

- The code builds against S-CORE 1.0.0 (`score_communication` 0.7.0, `score_baselibs` 0.3.0), on x86-64 and on ARM64.
- S-CORE 1.0.0, 0.10.0 and 0.5.0-alpha are measured on ARM64, see [below](#results). The
  [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) explains the numbers step by step.
- What changed recently, and what I'm working on: [CHANGELOG.md](CHANGELOG.md).

## How it works

The Master sends a "ping", the Reflector answers with a "pong", and the Master measures how long
the round trip took. Both sides note the time when they send and when they receive, so each direction
is measured on its own as well.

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

Each test runs with payloads of 64 B, 512 B, 4 KiB, 32 KiB, 256 KiB, 2 MiB and 10 MiB. There are
three tests:

| Test | What it does | What I expect |
|---|---|---|
| `BM_PingPong_NoFill` | sends the message without writing the payload | the same time for every size |
| `BM_PingPong` | writes the payload, then sends it; only the send is timed | the same time, until the payload no longer fits in the CPU cache |
| `BM_PingPong_FullEcho` | writes the payload, and the Reflector copies all of it back; everything is timed | time grows with the size |

The first test measures the middleware alone. The other two show what happens around it in a real
program: writing a big payload pushes other data out of the CPU cache, and copying costs time for
every byte. [docs/03](docs/03-benchmark-design.md) explains why one test wasn't enough.

There are three more choices:

- **One process or two** (`--role`). Two processes is the real IPC case.
- **Sleep or spin** (`--reception`). With `handler`, a side sleeps until mw::com notifies it. With `polling`
  it calls `GetNewSamples()` in a loop: much faster, but it keeps a CPU busy all the time.
- **More subscribers** (`--listeners`, `--role=listener`) that receive every ping and answer nothing, to see
  what fan-out costs.

A second program, `ipc_baseline_bench`, runs the same ping-pong **without** mw::com: with a futex, with a
Unix domain socket and with a spinning reader. It shows how much of a round trip is the kernel waking up a
thread, which no middleware can avoid. What is left is what mw::com adds.

## Results

Measured on 30 December 2026 on three of GitHub's ARM64 machines at the same time. The times are for a round trip, there
and back. They are medians: half of the round trips were faster. Where the machines differ, the table has the fastest and
the slowest one.

|  | v0.5.0-alpha | v0.10.0 | v1.0.0 | change to v1.0.0 | without mw::com |
|---|---|---|---|---|---|
| one process, sleeping | 16.0 … 18.1 µs | 14.7 … 16.9 µs | 14.6 … 16.6 µs | -9 … -8 % | 12.4 … 13.6 µs |
| two processes, sleeping | 18.8 … 26.3 µs | 17.7 … 24.2 µs | 17.6 … 23.3 µs | -11 … -6 % | 15.1 … 18.2 µs |
| two processes, polling | 1.99 … 2.24 µs | 1.02 … 1.12 µs | 0.97 … 1.04 µs | -55 … -52 % | 0.30 … 0.33 µs |

"Sleeping" means that a program does nothing until Linux wakes it up. "Polling" means that it looks for a new message all
the time. The last column is the same exchange without mw::com, with nothing but what Linux offers.

In plain words:

- **A big message takes as long as a small one.** From 64 B to 10 MiB the time changes by about 2 % at most. mw::com does not
  send the data, it only says where in the shared memory it is.
- **Waking up takes longer than the message.** Two processes that sleep need about 20 times as long as two that poll. Most of
  that is Linux, which has to wake up a program twice for every round trip. mw::com adds a few microseconds.
- **The releases got faster, most of all with 0.10.0.** When polling, a round trip takes half as long as in 0.5.0-alpha. When
  sleeping, it is 6 to 11 % shorter. The step from 0.10.0 to 1.0.0 is small: 4 to 10 % when polling, and 3 % at most when
  sleeping.

How far can you trust this? The *differences* between the releases are solid: they took turns on the same machine, twelve
rounds long, and three machines agree. The *times in microseconds* are only a rough guide, because GitHub shares these machines
between many users. They say nothing about the worst case.

The [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) has the charts, the
[results log](docs/results-log.md) the details of this and earlier runs, and
[docs/06](docs/06-comparing-releases.md#on-githubs-arm64-machines) says how to repeat it with a few clicks.

## Getting started on Windows (WSL 2)

The project only builds and runs on Linux (x86-64 or ARM64), so on Windows I use WSL 2 with Ubuntu. The idea is
to work entirely on the Linux side: the code lives in your Linux home folder, and VS Code connects to
it through WSL.

### 1. Install WSL 2 and Ubuntu

Open PowerShell as administrator and run:

```powershell
wsl --install -d Ubuntu
```

Restart if Windows asks you to. Then open "Ubuntu" from the Start menu and create your Linux user.

### 2. Install the tools

In the Ubuntu terminal:

```bash
sudo apt update && sudo apt install -y build-essential git util-linux python3
sudo curl -fsSL -o /usr/local/bin/bazel \
  https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64
sudo chmod +x /usr/local/bin/bazel
```

On an ARM64 machine take `bazelisk-linux-arm64` instead.

The `bazel` you just installed is actually Bazelisk. It reads `.bazelversion` and downloads the
right Bazel (8.8.2) the first time you use it.

### 3. Clone the repository into your Linux home

```bash
cd ~
git clone https://github.com/intilinux-eng/scrample-pingpong-bench.git
cd scrample-pingpong-bench
```

Don't put it under `/mnt/c/...`, which is your Windows drive. It works, but the build is much slower
there, and Bazel's symlinks don't always behave. If you already have a copy on the Windows side, use
the Linux one from now on, so you don't end up editing two copies.

### 4. Open it in VS Code

Install the [WSL extension](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-wsl)
in VS Code on Windows. Then, in the Ubuntu terminal, inside the project folder:

```bash
code .
```

VS Code opens with "WSL: Ubuntu" in the bottom-left corner. From now on the terminal, the tasks and
the debugger all run in Linux. VS Code also suggests the other extensions the project uses (C/C++,
Bazel, ShellCheck).

You can also do it from VS Code itself: run *WSL: Connect to WSL*, then *File > Open Folder* and
pick `~/scrample-pingpong-bench`.

### 5. Build

```bash
bazel build --config=host -c opt //src/benchmark:score_pingpong_bench
```

Or press Ctrl+Shift+B in VS Code. The first build downloads and compiles a good part of S-CORE, so
it takes a while: about 4 minutes on my 16-thread laptop, longer on a slow connection. After that,
builds are quick. (Tested in WSL 2 with Ubuntu 26.04 and GCC 15.2.)

Always use `--config=host`. It sets flags the S-CORE modules need, and without it the build fails.

### 6. Run it

```bash
bazel run --config=host -c opt //src/benchmark:score_pingpong_bench -- \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json \
  --benchmark_min_time=0.1s
```

In VS Code this is the task *bench: quick run (no real-time setup)* (*Terminal > Run Task...*). It
prints one line per test and payload size. If it gets to the end without an error, everything works.

To try two processes, open two terminals in the project folder:

```bash
# terminal 1: the Reflector waits for pings
bazel-bin/src/benchmark/score_pingpong_bench --role=reflector \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json

# terminal 2: the Master runs the tests
bazel-bin/src/benchmark/score_pingpong_bench --role=master \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json \
  --benchmark_min_time=0.1s
```

When the Master is done, stop the Reflector with Ctrl+C.

The program without mw::com needs no configuration:

```bash
bazel run --config=host -c opt //src/benchmark:ipc_baseline_bench -- --benchmark_min_time=0.1s
```

### What WSL 2 is good for (and what not)

WSL 2 is a virtual machine: Windows decides when its CPUs actually get to run. So the numbers you
get there tell you that the benchmark works, not how fast `mw::com` is. That's fine for writing
code and checking changes. For numbers you want to compare or publish, use GitHub's ARM64 machines
([docs/06](docs/06-comparing-releases.md#on-githubs-arm64-machines)) or a PC with native Linux, set up as described in
[docs/04](docs/04-linux-realtime-tuning.md).

## On native Linux

Steps 2, 3, 5 and 6 are the same. I've tested it on Ubuntu 26.10 with GCC 15. (On Ubuntu 26.10, GNU
ld 2.47 crashes on the way Bazel groups libraries when linking; `--config=host` turns that off.)

For real measurements there is a script:

```bash
src/benchmark/run_benchmark.sh                                  # one process
BENCH_MODE=split src/benchmark/run_benchmark.sh                 # two processes
BENCH_MODE=split BENCH_RECEPTION=polling src/benchmark/run_benchmark.sh
BENCH_MODE=split BENCH_LISTENERS=3 src/benchmark/run_benchmark.sh
BENCH_MODE=split BENCH_TOOL=baseline src/benchmark/run_benchmark.sh   # without mw::com
```

It builds with `-c opt` and then starts the benchmark with `taskset -c 2,3 chrt -f 99`: pinned to cores 2
and 3, with real-time priority. For that it asks for your sudo password once, to raise its own limits. Neither
the build nor the benchmark runs as root. It also warns you if the cores aren't isolated, the CPU governor
isn't `performance`, the machine is still busy, or the threads would end up on the same core.

You can change its settings with environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `BENCH_TOOL` | `mwcom` | `mwcom` = through mw::com, `baseline` = the same without it |
| `BENCH_MODE` | `single` | `single` = one process, `split` = two processes |
| `BENCH_RECEPTION` | `handler` | `handler` = sleep until notified, `polling` = spin |
| `BENCH_LISTENERS` | `0` | more subscribers: up to 4 in one process, up to 7 (a process each) with `split` |
| `BENCH_CORES` | `2,3` | core for the Master, core for the Reflector |
| `BENCH_SCHED` | `fifo` | `fifo` = `SCHED_FIFO` and locked memory, needs sudo. `other` = the normal scheduler. Polling uses `other` |
| `BENCH_RT_PRIO` | `99` | `SCHED_FIFO` priority |
| `BENCH_FORMAT` | `json` | `json` or `csv` |
| `BENCH_OUT` | `benchmark_results/<tool>_<mode>_<reception>_<time>.<format>` | where the results go |
| `BENCH_REPS` | `5` | how many times each test is repeated |

The script itself lists a few more at the top.

Anything else you put on the command line goes straight to Google Benchmark, for example
`src/benchmark/run_benchmark.sh --benchmark_filter='BM_PingPong/'`.

### Comparing S-CORE releases

```bash
tools/ab.py build                     # compile every release listed in tools/ab_versions.txt
tools/ab.py run                       # measure them in turns, about a quarter of an hour
tools/ab.py compare ab/runs/<time>    # what changed, with confidence intervals
```

Every release is built with its own S-CORE versions but with today's benchmark code.
[docs/06](docs/06-comparing-releases.md) explains the method and how to read the tables.

## Dev container

If you'd rather use Docker: install the *Dev Containers* extension in VS Code and run *Dev
Containers: Reopen in Container*. It uses the same image as
[eclipse-score/scrample](https://github.com/eclipse-score/scrample). Like WSL 2, it's good for
building and testing, not for measuring.

## Reading the output

Each line is one test at one payload size. `Time` is the average round trip. The label at the end of the
line says where the threads ran: `cpus 2 > 3 > 2` means that the Master sent from CPU 2, the Reflector
answered on CPU 3, and the pong arrived on CPU 2. If all three are the same, no message went from core to core
([docs/04](docs/04-linux-realtime-tuning.md#isolated-cores-and-threads-of-one-process)). At the end of each test,
Google Benchmark adds two more lines: `_BigO` is the curve it fitted across the sizes, and `_RMS`
says how well that curve fits (lower is better). For `BM_PingPong_NoFill` you want to see `(1)`,
meaning constant time, with a small RMS. If the RMS is high, ignore the fit and look at the times.

The extra columns:

| Counter | Meaning |
|---|---|
| `rtt_min_ns` … `rtt_max_ns` | round trip: min, mean, p50, p99, p99.9 (`p999`), max |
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

Only one message is on its way at any time. So "per second" here just means 1 / round trip, not the
most `mw::com` could push through if you kept sending.

## What's in the repository

```text
src/benchmark/
  pingpong_bench.cpp        the benchmark: payload, services, Master, Reflector, tests, main()
  ipc_baseline_bench.cpp    the same exchange without mw::com: futex, Unix socket, spinning
  round_trip_report.h       the four timestamps of a round trip and the counters made from them
  latency_stats.h           percentiles, and when there are too few samples for one (with a test)
  linux_environment.h       memory locking, pinning, description of the machine
  command_line.h            flags that both programs have
  BUILD.bazel               the Bazel targets
  etc/mw_com_config.json    mw::com configuration: Topic_A and Topic_B in shared memory
  etc/mw_com_config_fanout.json   the same with room for 8 subscribers
  run_benchmark.sh          optimised build + pinned real-time run
docs/                       my notes (see below)
site/                       the results page, published on GitHub Pages
site/data/raw/              the raw data behind the published results
tools/ab.py                 compares S-CORE releases, listed in tools/ab_versions.txt
tools/summarise_results.py  turns Google Benchmark JSON into Markdown tables, and makes copies to publish
tools/results_page.py       makes the data of the results page from the raw data
MODULE.bazel, .bazelrc      S-CORE dependencies and build flags
CHANGELOG.md                what changed, and what's in progress
.vscode/, .devcontainer/    VS Code tasks, debugger, IntelliSense, container
.github/workflows/          CI build and smoke test, measurements on ARM64, GitHub Pages deployment
```

If you're new to C++ or IPC, `pingpong_bench.cpp` has comments marked "Learning note" and a
suggested reading order at the top.

## My notes

| Note | What it covers |
|---|---|
| [01 Zero-copy IPC](docs/01-zero-copy-ipc.md) | why a zero-copy transfer doesn't depend on the size, what still does, and how `mw::com` does it |
| [02 mw::com API cheat sheet](docs/02-mw-com-api-cheatsheet.md) | the calls the benchmark uses, next to their `ara::com` names, and what changed between versions |
| [03 Benchmark design](docs/03-benchmark-design.md) | every measurement decision, and the mistake it avoids |
| [04 Linux real-time tuning](docs/04-linux-realtime-tuning.md) | core isolation, `SCHED_FIFO`, memory locking, and how to check each one |
| [05 LoLa internals](docs/05-lola-internals.md) | how S-CORE's shared-memory binding moves a sample without copying it, and what is special about it |
| [06 Comparing releases](docs/06-comparing-releases.md) | how to tell a real difference between two versions from noise |
| [Results log](docs/results-log.md) | measured runs, with what you need to know to trust them |

To add a note, create `docs/NN-topic.md` and add a line here. I only keep notes on things that took
some effort to find out: a decision and why, a trap, an API detail I checked.

## Using it in a scrample fork

`src/benchmark/` doesn't depend on anything else in this repository. Copy it into a fork of
[eclipse-score/scrample](https://github.com/eclipse-score/scrample) and add this line to that
repository's `MODULE.bazel`:

```starlark
bazel_dep(name = "google_benchmark", version = "1.9.5", repo_name = "com_github_google_benchmark")
```

## Known issues

- The benchmark needs about 100 MiB in `/dev/shm` (5 slots × 10 MiB × 2 topics), and 150 MiB with more
  subscribers.
- Starting `--role=listener` by hand needs a manifest with its own `"applicationID"` for each process.
  Otherwise mw::com takes it for a restart of the Reflector, and one of the two aborts.
  `run_benchmark.sh` takes care of it; [docs/02](docs/02-mw-com-api-cheatsheet.md) explains it.
- If the Reflector crashes, the Master ends with a segmentation fault. That is Google Benchmark 1.9.5, which does not
  expect that all measurements of a test fail. The first error message is the one to look at.
- After a crash, the next run with more subscribers (`BENCH_LISTENERS`) fails once with "no pong received during the
  handshake", and the one after that works. The subscribers start first and find what the crashed Master has left behind.
  From then on they are fine, but the Reflector is never notified. I have seen this with all three S-CORE releases and
  haven't looked for the cause in LoLa yet.
- Some shared-memory files can stay in `/dev/shm` after a run. That's on purpose: LoLa only deletes a
  topic's shared memory when no reader is connected any more, so that a reader can carry on, or
  recover after a crash. After a two-process run it's Topic_A (`lola-*-0000000000006433-*`), after a
  one-process run Topic_B (`lola-*-0000000000006434-*`). The next run replaces them by itself. If no
  benchmark is running, you can also delete them with `rm /dev/shm/lola-*-000000000000643[34]-*`.
  [docs/05](docs/05-lola-internals.md#built-to-survive-crashes) explains why. They do get in the way if they
  belong to another user, for example to root after a run with `sudo` ("Unable to offer ..."), because only
  the owner can replace them. `run_benchmark.sh` removes them in that case.
- At start-up you'll see `mw::log initialization error: ... No logging configuration files could be
  found`. The benchmark has no logging configuration, so `mw::log` just prints to the console. You
  can ignore it.
- In two-process mode the Reflector can print `Sending UnregisterEventNotificationMessage ... failed`
  when the Master has already exited. That's harmless too.
- The `mw::com` API changes between S-CORE releases. [docs/02](docs/02-mw-com-api-cheatsheet.md#what-changed-since-011)
  lists what changed and when.

## License

Apache-2.0, see [LICENSE](LICENSE). The benchmark follows the structure of the S-CORE sample
application [scrample](https://github.com/eclipse-score/scrample), which is also Apache-2.0.
