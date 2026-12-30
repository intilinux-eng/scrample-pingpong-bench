# Results log

Measured runs go here, newest first. A number without its context cannot be compared or trusted, so
every entry records the machine and the setup, and links to the raw files.

Since December 2026 the published runs come from GitHub's ARM64 machines. Anyone can repeat them there, and three machines
at once show whether a difference is real. They are shared virtual machines, though:

- **Changes between releases count.** The releases take turns on the same machine.
- **Times in microseconds are a rough guide.** Another machine gives other times.
- **The slowest round trips mean nothing.** Any other user of the same computer can cause them.

Smoke tests, WSL 2 and containers do not belong here.

## 2026-12-30, three ARM64 machines: S-CORE 1.0.0, 0.10.0 and 0.5.0-alpha

The [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) shows this run with charts and explains it.

| | |
|---|---|
| Commit | `194090d` |
| Machines | Three virtual machines of GitHub (`ubuntu-24.04-arm`), 4 CPUs each, no hyper-threads. Number 1: Arm Neoverse V3. Numbers 2 and 3: Arm Neoverse N2 |
| Kernel | `7.0.0-1020-azure`, PREEMPT_RT: no, no isolated CPUs |
| Compiler | GCC 13.3, `-c opt` |
| Setup | CPUs 2 and 3. Sleeping: `SCHED_FIFO` 99, memory locked. Polling: normal scheduler |
| Method | `tools/ab.py`: 12 rounds in changing order, 0.5 s for each payload size. Every value stands for at least 24 000 round trips |
| Raw data | [machine 1](../site/data/raw/2026-12-30_arm64-1), [machine 2](../site/data/raw/2026-12-30_arm64-2), [machine 3](../site/data/raw/2026-12-30_arm64-3) |
| Run | [compare releases, 52732396299](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/52732396299) |

All machines together, from the fastest to the slowest one. Median round trip, mean over all payload sizes,
`BM_PingPong_NoFill`:

|  | v0.5.0-alpha | v0.10.0 | v1.0.0 | change to v1.0.0 | without mw::com |
|---|---|---|---|---|---|
| one process, sleeping | 16.0 … 18.1 µs | 14.7 … 16.9 µs | 14.6 … 16.6 µs | -9 … -8 % | 12.4 … 13.6 µs |
| two processes, sleeping | 18.8 … 26.3 µs | 17.7 … 24.2 µs | 17.6 … 23.3 µs | -11 … -6 % | 15.1 … 18.2 µs |
| two processes, polling | 1.99 … 2.24 µs | 1.02 … 1.12 µs | 0.97 … 1.04 µs | -55 … -52 % | 0.30 … 0.33 µs |

Each machine on its own, with the change against v0.5.0-alpha and its 95 % confidence interval. The times are medians over
all rounds. The changes compare the releases round by round, so they do not follow exactly from the times.

**one process, sleeping**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1, Arm Neoverse V3 | 15.95 µs | 14.71 µs, -7.8 % (-8.7 … -6.8) | 14.59 µs, -8.5 % (-9.3 … -7.6) |
| 2, Arm Neoverse N2 | 18.06 µs | 16.58 µs, -7.9 % (-8.6 … -7.2) | 16.38 µs, -9.1 % (-10.0 … -8.2) |
| 3, Arm Neoverse N2 | 18.05 µs | 16.89 µs, -6.5 % (-7.2 … -5.9) | 16.64 µs, -7.8 % (-8.5 … -7.1) |

**two processes, sleeping**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1, Arm Neoverse V3 | 18.79 µs | 17.66 µs, -6.0 % (-6.7 … -5.3) | 17.59 µs, -6.3 % (-7.0 … -5.7) |
| 2, Arm Neoverse N2 | 22.78 µs | 22.46 µs, -3.5 % (-5.6 … -1.3) | 21.94 µs, -5.6 % (-8.4 … -2.7) |
| 3, Arm Neoverse N2 | 26.26 µs | 24.24 µs, -8.2 % (-11.3 … -4.9) | 23.25 µs, -10.9 % (-12.7 … -9.0) |

**two processes, polling**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1, Arm Neoverse V3 | 1.99 µs | 1.02 µs, -49.5 % (-50.2 … -48.7) | 0.97 µs, -51.6 % (-52.3 … -50.9) |
| 2, Arm Neoverse N2 | 2.17 µs | 1.12 µs, -49.1 % (-50.9 … -47.2) | 1.01 µs, -54.1 % (-56.8 … -51.1) |
| 3, Arm Neoverse N2 | 2.24 µs | 1.08 µs, -52.3 % (-53.6 … -51.1) | 1.04 µs, -54.6 % (-56.8 … -52.4) |

### Observations

- **Zero-copy holds on ARM64.** Between 64 B and 10 MiB the median of v1.0.0 changes by 2.1 % at most (two processes on
  machine 2), and by less than 1 % in seven of the nine cases.
- **About one microsecond saved, however the programs wait.** From v0.5.0-alpha to v1.0.0 a round trip got 0.8 to 1.7 µs
  shorter in eight of nine cases. When polling, that is half of it. When sleeping, it is a small part, because the wake-up
  takes so long. This fits the explanation in [05](05-lola-internals.md#receiving): the data path got faster, the wake-up
  did not. The ninth case, two processes that sleep on machine 3, saved 3.0 µs. With every release this case is also slower
  there than on machine 2, which has the same CPU. I have no explanation for either yet.
- **Most of it came with v0.10.0.** Compared directly, v1.0.0 is 4.3 to 9.8 % faster than v0.10.0 when polling. In one process
  that sleeps it is about 1 % faster on machines 2 and 3, and on machine 1 no difference was shown. In two processes that
  sleep, only machine 3 shows a difference (−3.0 %, −5.7 … −0.1).
- **What mw::com adds** to the same exchange without it: 2.2 to 3.0 µs in one process, 2.5 to 5.4 µs in two, 0.6 to 0.7 µs
  when polling.
- **A futex would be quicker than a socket.** LoLa wakes up other processes through a Unix domain socket. The same wake-up
  through a futex takes 2.8 to 4.4 µs less for a round trip. That is more than all releases since v0.5.0-alpha have saved.
- **Copying is what costs time.** If the Master writes all bytes and the Reflector copies them back, 10 MiB take 600 to 757 µs
  instead of about 20.
- **Two earlier runs, one machine each,** gave the same picture: −54 and −51 % when polling, −6 and −9 % in one process, −5 and
  −6 % in two. Their raw data is not published.
- **Next:** the same on a machine of my own with isolated cores, where the slowest round trips mean something too.

## 2026-11-11, Ryzen laptop, pinned cores, normal scheduler (learning run)

Not a real-time result: no `SCHED_FIFO`, no isolated cores, memory not locked, desktop session
running. The shapes of the curves are reliable; the tail values (p99.9, max) are not. The
commented charts are on a [page of their own](https://intilinux-eng.github.io/scrample-pingpong-bench/laptop.html).

**Corrections, 2026-12-30.** The measurements are the same, but five things about them were wrong:

- "max" is the median of the five repetitions' maxima, not the worst case. The worst case of the
  single-process run can still be taken from its raw file. For two processes it is lost, because that file
  contains only aggregates (`--benchmark_report_aggregates_only`).
- In one process the maximum may show the benchmark and not the middleware: its receive handler could wait
  for its own lock ([03](03-benchmark-design.md), section 11). That is fixed since.
- Percentiles without enough samples are gone from the tables ("–"): p99.9 of the full echo at 2 MiB and
  10 MiB, and its p99 at 10 MiB. At 10 MiB a repetition had 642 round trips, so the p99.9 was the maximum.
- "One-way" is half the round trip, not a measured direction. Double the values to get what was really
  measured. The results page now shows round trips.
- The notification between two processes went over a Unix domain socket, not over a POSIX message queue
  (see [05](05-lola-internals.md#notifications-take-a-side-channel)).

| | |
|---|---|
| Commit | `4f2c959` |
| Machine | AMD Ryzen 9 7940HS, 8 cores / 16 threads (Zen 4), 1 MiB L2 per core, 16 MiB L3, 28 GiB RAM |
| Kernel | `7.3.0-9-generic` (Ubuntu 26.10), PREEMPT_RT: no (PREEMPT_DYNAMIC) |
| Compiler | GCC 15.3, `-c opt` |
| Boot parameters | none (`quiet splash`) |
| Governor | powersave (amd-pstate, EPP `balance_performance`) |
| Topology | single process on cores 2,3 / two processes, Master core 2, Reflector core 3; `SCHED_OTHER` via `taskset`, no `chrt` |
| cyclictest max | not measured |
| Load average at start | 8.4 (single process), 2.8 (two processes): the machine was not idle, one more reason not to trust the tails |
| Repetitions | 5; every value below is the median over the repetitions |
| Raw data | `benchmark_results/linux_single.json`, `benchmark_results/linux_split.json` (local, untracked); condensed in [`site/data/results.json`](../site/data/results.json) |

### Observations

- **Zero-copy holds.** `BM_PingPong_NoFill` is flat from 64 B to 10 MiB: 6.6 µs in one process,
  13.5 µs in two, fitted O(1) with 1 % RMS in both.
- **The fill outside the timer still costs.** `BM_PingPong` rises to 13.8 µs (single) and 31.9 µs
  (two processes) at 10 MiB. Writing 10 MiB evicts the L2/L3 working set of the next round trip.
  Its O(log N) fit has an RMS of about 180 %, so it does not describe the data.
- **FullEcho falls off the L3 cliff.** 2 MiB → 10 MiB is 5× the data but 8× the time (129 µs →
  1048 µs): about 50 GB/s effective while the buffers fit in L3, about 30 GB/s once they go to DRAM.
- **Two processes need about 7 µs more per round trip.** In one process a worker thread of mw::com calls the
  receive handlers (`NotifyEventLocally`); across processes the notification goes through a Unix domain
  socket. A control run with two cores per process (Master 2,3, Reflector 4,5; NoFill only, 3 repetitions)
  gave 14.0 µs at 64 B and 14.6 µs at 10 MiB, so core sharing is not the cause. A likely one was found later:
  two processes need two thread wake-ups per round trip, one process only one
  ([03](03-benchmark-design.md), section 14).
- **Long tail from the normal scheduler.** NoFill one-way p50 is about 3.2 µs, p99.9 about 7 µs, but
  the max per run ranges from about 30 µs to 1.4 ms. At 4 KiB the single-process max (151 µs) is
  higher than the two-process max (106 µs): a max is one sample and mostly measures disturbances.
- **Next:** repeat with `isolcpus`, `SCHED_FIFO` (`run_benchmark.sh`), the performance governor and
  a `cyclictest` baseline, and compare the tail.

#### Single process (cores 2,3)

**BM_PingPong**, fitted complexity lgN, RMS 183 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 6.5 | 3200 | 4108 | 6677 | 89957 | 710 |
| 512 B | 6.4 | 3176 | 4058 | 6261 | 76177 | 446 |
| 4 KiB | 6.5 | 3181 | 4262 | 7914 | 71344 | 723 |
| 32 KiB | 6.6 | 3200 | 4433 | 30204 | 103132 | 1506 |
| 256 KiB | 6.6 | 3240 | 4874 | 10960 | 94386 | 1133 |
| 2 MiB | 8.0 | 4117 | 7774 | 24840 | 646842 | 3477 |
| 10 MiB | 13.8 | 5440 | 16074 | 30525 | 820345 | 7103 |

**BM_PingPong_NoFill**, fitted complexity (1), RMS 1 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 6.7 | 3241 | 4738 | 7608 | 196430 | 1022 |
| 512 B | 6.7 | 3251 | 4969 | 9828 | 1381843 | 5692 |
| 4 KiB | 6.6 | 3230 | 4513 | 6922 | 151303 | 553 |
| 32 KiB | 6.7 | 3236 | 4869 | 7689 | 105906 | 501 |
| 256 KiB | 6.6 | 3231 | 4598 | 7078 | 171214 | 656 |
| 2 MiB | 6.5 | 3236 | 4474 | 6988 | 30700 | 300 |
| 10 MiB | 6.6 | 3246 | 4508 | 7003 | 87222 | 383 |

**BM_PingPong_FullEcho**, fitted complexity NlgN, RMS 17 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 7.3 | 3536 | 5234 | 8140 | 313440 | 1308 |
| 512 B | 7.3 | 3542 | 5330 | 9062 | 1078400 | 3610 |
| 4 KiB | 7.4 | 3656 | 5254 | 8410 | 442494 | 1809 |
| 32 KiB | 9.3 | 4463 | 7033 | 10529 | 111682 | 888 |
| 256 KiB | 16.9 | 8526 | 15048 | 21624 | 488406 | 3263 |
| 2 MiB | 128.8 | 61030 | 111126 | – | 489658 | 16217 |
| 10 MiB | 1047.7 | 513716 | – | – | 864280 | 67798 |

#### Two processes (Master core 2, Reflector core 3)

**BM_PingPong**, fitted complexity lgN, RMS 180 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 14.2 | 6702 | 10374 | 36506 | 1208014 | 10574 |
| 512 B | 13.5 | 6557 | 8991 | 13484 | 363486 | 2414 |
| 4 KiB | 13.9 | 6577 | 9852 | 27159 | 827012 | 6284 |
| 32 KiB | 13.6 | 6547 | 9226 | 13364 | 1021042 | 5830 |
| 256 KiB | 14.0 | 6662 | 9638 | 29152 | 1310514 | 10943 |
| 2 MiB | 15.6 | 7248 | 13178 | 42888 | 1022524 | 10119 |
| 10 MiB | 31.9 | 12818 | 113735 | 618632 | 1348553 | 37163 |

**BM_PingPong_NoFill**, fitted complexity (1), RMS 1 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 13.6 | 6562 | 9192 | 12908 | 467554 | 2962 |
| 512 B | 13.7 | 6556 | 9482 | 17126 | 941208 | 5841 |
| 4 KiB | 13.3 | 6527 | 8766 | 11476 | 106076 | 986 |
| 32 KiB | 13.4 | 6532 | 8946 | 12117 | 135128 | 820 |
| 256 KiB | 13.5 | 6637 | 8766 | 13234 | 182760 | 1216 |
| 2 MiB | 13.7 | 6537 | 9307 | 22095 | 803865 | 5871 |
| 10 MiB | 13.3 | 6502 | 8826 | 12137 | 222726 | 1503 |

**BM_PingPong_FullEcho**, fitted complexity NlgN, RMS 16 %

| Payload | RTT (µs) | RTT/2 p50 (ns) | p99 (ns) | p99.9 (ns) | median max (ns) | stddev (ns) |
|---|---|---|---|---|---|---|
| 64 B | 14.0 | 6792 | 9497 | 23202 | 874728 | 4811 |
| 512 B | 13.9 | 6822 | 9277 | 13199 | 163350 | 899 |
| 4 KiB | 14.3 | 7018 | 9578 | 15443 | 407255 | 3730 |
| 32 KiB | 17.2 | 8386 | 12623 | 19996 | 901401 | 4681 |
| 256 KiB | 22.0 | 10469 | 18964 | 29172 | 784175 | 5985 |
| 2 MiB | 135.9 | 62012 | 162293 | – | 622488 | 21710 |
| 10 MiB | 1017.2 | 495424 | – | – | 1203841 | 55703 |

## How to add an entry

**From GitHub's ARM64 machines.** [06](06-comparing-releases.md#on-githubs-arm64-machines) has the steps, from starting the
workflow to the tables for this file.

**From a machine of your own:**

1. Prepare the machine as in [04 Linux real-time tuning](04-linux-realtime-tuning.md).
2. Run the benchmark in both topologies, and the baseline next to it:

   ```bash
   for mode in single split; do
     BENCH_MODE=$mode src/benchmark/run_benchmark.sh
     BENCH_MODE=$mode BENCH_TOOL=baseline src/benchmark/run_benchmark.sh
   done
   ```

3. Let `tools/summarise_results.py` make the tables. It also puts copies of the result files, without host name and paths, into
   the folder `raw/` next to `--out`. Move those to `site/data/raw/<date>_<machine>/`:

   ```bash
   tools/summarise_results.py --out benchmark_results/summary.json \
     --label "one process" benchmark_results/mwcom_single_….json benchmark_results/baseline_single_….json \
     --label "two processes" benchmark_results/mwcom_split_….json benchmark_results/baseline_split_….json
   ```

4. Copy the template and paste the tables. Kernel, governor, scheduler, isolated cores, versions and the load
   at the start are in the `context` block of every result file, so only what a program cannot know has to be
   written by hand.

For a comparison of S-CORE releases use `tools/ab.py` instead ([06](06-comparing-releases.md)) and paste its
tables.

## Template

```markdown
## YYYY-MM-DD, <short label>

| | |
|---|---|
| Machine | <laptop or board, CPU model, RAM, power supply, cooling> |
| cyclictest max | <µs, 60 s run on the same cores> |
| Raw data | [`site/data/raw/<folder>`](../site/data/raw/<folder>) |

<tables from tools/summarise_results.py>

### Observations

<What the numbers show, what was unexpected, what to try next.>
```
