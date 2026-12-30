# Ping-pong benchmark for score::mw::com

[![build](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml/badge.svg)](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/workflows/build.yml)

How long does a message take from one program to another with `score::mw::com`? That is the IPC middleware of
[Eclipse S-CORE](https://github.com/eclipse-score), an open-source platform for car computers. This benchmark measures it for
messages from 64 B to 10 MiB, and compares the S-CORE releases with each other.

**[See the results with charts](https://intilinux-eng.github.io/scrample-pingpong-bench/)**

## Results

| Round trip | v0.5.0-alpha | v0.10.0 | v1.0.0 | change to v1.0.0 | without mw::com |
|---|---|---|---|---|---|
| One process, sleeping | 18.4 µs | 17.2 µs | 16.8 µs | −11.1 … −5.7 % | 14.0 µs |
| Two processes, sleeping | 24.7 µs | 23.2 µs | 23.5 µs | −11.9 … −2.6 % | 18.7 µs |
| Two processes, polling | 2.29 µs | 1.10 µs | 1.04 µs | −56.1 … −53.5 % | 0.31 µs |

- **The size does not matter.** 10 MiB take as long as 64 B, within 1 %. mw::com does not send the data, it only says where
  in shared memory it is. An application that writes 10 MiB and copies them back needs 630 µs instead of 23.
- **Waking up takes longer than the message.** Programs that sleep need more than 20 times as long as programs that poll.
  Most of that is Linux, mw::com adds only a few microseconds.
- **The releases got faster,** by 1.2 to 1.6 µs for a round trip since v0.5.0-alpha. Most of it came with v0.10.0.

The times are medians. **Sleeping:** the receiver does nothing until Linux wakes it up. **Polling:** it looks for a message all
the time, which keeps a CPU busy. **Change:** the smallest and the largest one of six machines. **Without mw::com:** the same
exchange with nothing but what Linux offers.

## How it was tested

The Master sends a ping, and the Reflector answers with a pong. The clock runs from sending the ping until the Master holds
the pong. The two are separate programs, or two threads of the same program ("one process").

| | |
|---|---|
| **Machines** | 6 virtual machines of GitHub ([`ubuntu-24.04-arm`](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)), all with the same hardware |
| **Processor** | Arm Neoverse N2 (Azure Cobalt 100), 4 cores, no hyper-threads |
| **Caches** | per core: 64 KiB L1 data, 64 KiB L1 instructions, 1 MiB L2. Shared: 128 MiB L3 |
| **Memory** | 16 GB |
| **System** | Ubuntu 24.04, Linux 7.0 without PREEMPT_RT |
| **Compiler** | GCC 13.3, `-c opt` |
| **Settings** | on CPUs 2 and 3, not isolated. Sleeping: `SCHED_FIFO` 99, locked memory. Polling: normal scheduler |
| **Messages** | 64 B, 512 B, 4 KiB, 32 KiB, 256 KiB, 2 MiB, 10 MiB |
| **Repetitions** | 12 rounds. Each one measures every release, in changing order, with over 23 000 round trips per size |
| **Date** | 30 December 2026 |

- **The differences between the releases are solid.** They ran the same benchmark in turns on the same machine, and six
  machines show the same picture.
- **The times are a rough guide.** Virtual machines share a computer with others, and your board is a different one.
- **The worst case is not measured.** That needs a computer that does nothing else, prepared for real time.

All published numbers are made in this way, by [one script](tools/measure.sh). Anyone can repeat it for free in a fork:
*Actions*, *measure*, *Run workflow*. Read more about [the method](docs/06-comparing-releases.md), or see
[every run](docs/results-log.md) and the [raw data](site/data/raw).

## Try it

On Linux, x86-64 or ARM64. On Windows, [step by step with WSL 2](docs/windows-wsl2.md).

```bash
# Tools: a compiler, and Bazelisk, which fetches the right version of Bazel
sudo apt update && sudo apt install -y build-essential curl git util-linux python3
sudo curl -fsSL -o /usr/local/bin/bazel \
  https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-$(dpkg --print-architecture)
sudo chmod +x /usr/local/bin/bazel

# Build and run. The first build takes several minutes, it compiles a good part of S-CORE
git clone https://github.com/intilinux-eng/scrample-pingpong-bench.git
cd scrample-pingpong-bench
bazel run --config=host -c opt //src/benchmark:score_pingpong_bench -- \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json --benchmark_min_time=0.1s
```

It prints one line for each test and size. [Running the benchmark](docs/running.md) explains the output, all settings and the
known issues.

## Where to find what

| | |
|---|---|
| [Benchmark](src/benchmark) | start with `pingpong_bench.cpp`, it is commented for readers who are new to C++ or IPC |
| [Tools](tools) | `measure.sh` makes the published numbers, `ab.py` compares releases |
| [Running the benchmark](docs/running.md) | settings, output, known issues, use in a fork of scrample |
| [01 Zero-copy IPC](docs/01-zero-copy-ipc.md) | why the size does not matter, and what still does |
| [02 mw::com API](docs/02-mw-com-api-cheatsheet.md) | the calls, next to their `ara::com` names |
| [03 Benchmark design](docs/03-benchmark-design.md) | every decision, and the mistake it avoids |
| [04 Real-time tuning](docs/04-linux-realtime-tuning.md) | how to prepare a Linux machine, and how to check it |
| [05 LoLa internals](docs/05-lola-internals.md) | how mw::com moves a message through shared memory |
| [06 Comparing releases](docs/06-comparing-releases.md) | how to tell a real difference from noise |
| [Changelog](CHANGELOG.md) | what changed, and what comes next |

This is a personal project and not part of S-CORE. Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
