# Ping-pong benchmark for score::mw::com

[![build](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml/badge.svg)](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml)

This repository measures how fast `score::mw::com` gets a message from one program to another.
`score::mw::com` is the IPC middleware of [Eclipse S-CORE](https://github.com/eclipse-score). It
works through shared memory, so in theory a 10 MiB message costs the same as a 64-byte one: the
data is never copied, only a reference to it is handed over. I wanted to check whether that holds,
and to learn how the middleware works along the way.

There are two parts:

- the benchmark, in `src/benchmark/` (C++, built with Bazel and Google Benchmark);
- my notes, in `docs/`: zero-copy IPC, the `mw::com` API, and Linux real-time tuning.

## Where things stand

- The code builds against S-CORE 1.0.0 (`score_communication` 0.7.0, `score_baselibs` 0.3.0).
- The numbers on the [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) are
  older: they come from S-CORE v0.5.0-alpha (`score_communication` 0.1.1). A first comparison showed
  v0.10.0 about 23 % faster in a single process. I haven't measured 1.0.0 yet.
- What changed recently, and what I'm working on: [CHANGELOG.md](CHANGELOG.md).

## How it works

The Master sends a "ping", the Reflector answers with a "pong", and the Master measures how long
the round trip took. Half of that is the one-way latency.

```mermaid
sequenceDiagram
    participant M as Master (benchmark thread)
    participant R as Reflector (mw::com receive handler)
    M->>M: Allocate() slot in shared memory, write payload
    Note over M: t0 = steady_clock::now()
    M->>R: Send(ping) on Topic_A
    R->>R: Allocate() slot, copy header (or whole payload)
    R->>M: Send(pong) on Topic_B
    Note over M: t1 = steady_clock::now() in the receive handler
    M->>M: RTT = t1 - t0, one-way latency = RTT / 2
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

Master and Reflector can run in one process or in two. Two processes is the real IPC case.

## Results so far

The first real run was on a laptop (Ryzen 9 7940HS, native Ubuntu), with the cores pinned but no
real-time setup. For `BM_PingPong_NoFill` the round trip was 6.6 µs in one process and 13.5 µs in
two, and it stayed flat from 64 B to 10 MiB. So the transfer really doesn't get slower with bigger
messages. The [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) has the charts
and explains each curve.

## Getting started on Windows (WSL 2)

The project only builds and runs on Linux x86-64, so on Windows I use WSL 2 with Ubuntu. The idea is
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

### What WSL 2 is good for (and what not)

WSL 2 is a virtual machine: Windows decides when its CPUs actually get to run. So the numbers you
get there tell you that the benchmark works, not how fast `mw::com` is. That's fine for writing
code and checking changes. For numbers you want to compare or publish, use a PC with native Linux,
set up as described in [docs/04](docs/04-linux-realtime-tuning.md).

## On native Linux

Steps 2, 3, 5 and 6 are the same. I've tested it on Ubuntu 26.10 with GCC 15. (On Ubuntu 26.10, GNU
ld 2.47 crashes on the way Bazel groups libraries when linking; `--config=host` turns that off.)

For real measurements there is a script:

```bash
src/benchmark/run_benchmark.sh                    # one process
BENCH_MODE=split src/benchmark/run_benchmark.sh   # two processes
```

It builds with `-c opt` and then starts the benchmark with `sudo taskset -c 2,3 chrt -f 99`: pinned
to cores 2 and 3, with real-time priority. It asks for your sudo password, but the build itself never
runs as root. It also warns you if the cores aren't isolated or the CPU governor isn't
`performance`.

You can change its settings with environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `BENCH_CORES` | `2,3` | core for the Master, core for the Reflector |
| `BENCH_RT_PRIO` | `99` | `SCHED_FIFO` priority |
| `BENCH_MODE` | `single` | `single` = one process, `split` = two processes |
| `BENCH_FORMAT` | `json` | `json` or `csv` |
| `BENCH_OUT` | `benchmark_results/pingpong_<timestamp>.<format>` | where the results go |
| `BENCH_REPS` | `5` | how many times each test is repeated |

Anything else you put on the command line goes straight to Google Benchmark, for example
`src/benchmark/run_benchmark.sh --benchmark_filter='BM_PingPong/'`.

### Comparing S-CORE versions

```bash
tools/ab_benchmark.sh v0.5.0-alpha=4f2c959 v0.10.0=ff41bd7 v1.0.0=HEAD
BENCH_MODE=split tools/ab_benchmark.sh v0.10.0=ff41bd7 v1.0.0=HEAD
```

Each argument is a label and a commit of this repository (or an existing binary). The script builds
every commit with its own S-CORE versions but with today's benchmark source, waits for the machine to
calm down, and then runs the versions in turns. The result is a Markdown table that says "within noise"
where the rounds of two versions overlap. The options are listed at the top of the script.

## Dev container

If you'd rather use Docker: install the *Dev Containers* extension in VS Code and run *Dev
Containers: Reopen in Container*. It uses the same image as
[eclipse-score/scrample](https://github.com/eclipse-score/scrample). Like WSL 2, it's good for
building and testing, not for measuring.

## Reading the output

Each line is one test at one payload size. `Time` is the average round trip. At the end of each test,
Google Benchmark adds two more lines: `_BigO` is the curve it fitted across the sizes, and `_RMS`
says how well that curve fits (lower is better). For `BM_PingPong_NoFill` you want to see `(1)`,
meaning constant time, with a small RMS. If the RMS is high, ignore the fit and look at the times.

The extra columns:

| Counter | Meaning |
|---|---|
| `oneway_min_ns` … `oneway_max_ns` | one-way latency (round trip / 2): min, mean, p50, p99, p99.9, max |
| `jitter_stddev_ns` | standard deviation of the one-way latency |
| `jitter_peak_to_peak_ns` | max minus min of the one-way latency |
| `items_per_second` | round trips per second, from the measured round-trip times |
| `bytes_per_second` | payload bytes per second carried by the pings |
| `wall_round_trips_per_sec` | round trips per second by the wall clock, including writing the payload |
| `payload_bytes` | payload size of this line |

Only one message is on its way at any time. So "per second" here just means 1 / round trip, not the
most `mw::com` could push through if you kept sending.

## What's in the repository

```text
src/benchmark/
  pingpong_bench.cpp        the benchmark: payload, services, Master, Reflector, tests, main()
  BUILD.bazel               the score_pingpong_bench target
  etc/mw_com_config.json    mw::com configuration: Topic_A and Topic_B in shared memory
  run_benchmark.sh          optimised build + pinned real-time run
docs/                       my notes (see below)
site/                       the results page, published on GitHub Pages
tools/summarise_results.py  turns Google Benchmark JSON into the page's data and Markdown tables
tools/ab_benchmark.sh       runs several S-CORE versions in turns; compare_ab.py makes the tables
MODULE.bazel, .bazelrc      S-CORE dependencies and build flags
CHANGELOG.md                what changed, and what's in progress
.vscode/, .devcontainer/    VS Code tasks, debugger, IntelliSense, container
.github/workflows/          CI build and smoke test, GitHub Pages deployment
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

- The benchmark needs about 100 MiB in `/dev/shm` (5 slots × 10 MiB × 2 topics).
- Some shared-memory files can stay in `/dev/shm` after a run. That's on purpose: LoLa only deletes a
  topic's shared memory when no reader is connected any more, so that a reader can carry on, or
  recover after a crash. After a two-process run it's Topic_A (`lola-*-0000000000006433-*`), after a
  one-process run Topic_B (`lola-*-0000000000006434-*`). The next run replaces them by itself. If no
  benchmark is running, you can also delete them with `rm /dev/shm/lola-*-000000000000643[34]-*`.
  [docs/05](docs/05-lola-internals.md#built-to-survive-crashes) explains why.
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
