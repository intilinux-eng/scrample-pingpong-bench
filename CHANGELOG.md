# Changelog

What changed in this repository, newest first, and what is being worked on right now. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). There are no version tags; entries
are dated. Measured numbers live in the [results log](docs/results-log.md), not here.

## Work in progress

- **A machine of my own.** The published results now come from GitHub's ARM64 machines. They show how the releases differ, but
  not the worst case, because other users share these machines. Next is a run on the laptop, or better on an ARM64 board, with
  isolated cores.
- **Lost notifications after a crash.** The README describes it under "Known issues". The next steps are to find the cause in
  LoLa and to report it.
- **A quicker wake-up.** On ARM64 a futex wakes up another process 1.4 to 2.2 µs faster than the Unix domain socket that LoLa
  uses. To be discussed with the maintainers: there may be good reasons for the socket.
- **Upstream.** [eclipse-score/scrample](https://github.com/eclipse-score/scrample) still pins
  v0.5.0-alpha. Its update PRs stall (the repository has no CODEOWNERS and no owning team in the
  S-CORE project plan). The plan is to ask on the S-CORE channels whether scrample is still
  maintained before offering the fixes found here.

## Unreleased

### Added

- `ipc_baseline_bench`: the same ping-pong without mw::com, over a futex, over a Unix domain socket with
  the system calls that LoLa makes, and with a spinning reader. It shows how much of a round trip is
  the kernel.
- Each direction is measured on its own. The Reflector puts its timestamps into the pong. New counters:
  `ping_*`, `pong_*`, `turnaround_*`, and `send_call_*` for how long `Send()` keeps the sender busy.
- `--reception=polling`: both sides spin on `GetNewSamples()` instead of registering a receive handler.
- More subscribers: `--listeners=N` in the Reflector's process, `--role=listener` in processes of their own,
  with `etc/mw_com_config_fanout.json`.
- Every result says on which CPUs the threads ran (`cpus 2 > 3 > 2`) and how many messages went from one CPU
  to another.
- The result file describes the machine: kernel, scheduler, isolated CPUs, governor, clock source,
  compiler, locked memory, S-CORE versions, commit.
- `tools/ab.py` builds several S-CORE releases with the same benchmark, waits until the machine is idle, measures
  them in alternated rounds and prints the differences with confidence intervals.
  [docs/06](docs/06-comparing-releases.md) explains it.
- `tools/summarise_results.py` publishes the raw files next to the results, without the host name and the path
  of the executable.
- `run_benchmark.sh`: `BENCH_TOOL`, `BENCH_RECEPTION`, `BENCH_LISTENERS`, `BENCH_SCHED` and others, see the README.
- Tests for the statistics and the tools, and a smoke test of every mode in CI, on x86-64 and on ARM64.
- **Results for ARM64**, with S-CORE 1.0.0, 0.10.0 and 0.5.0-alpha: in the README, in the
  [results log](docs/results-log.md) and on a new [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/)
  that explains them in plain words. The raw data is in `site/data/raw/`. The page about the run on the laptop is still
  there, as `laptop.html`.
- The workflow `compare releases` measures on three of GitHub's ARM64 machines at once: the S-CORE releases against each
  other, and all tests with the newest one. [docs/06](docs/06-comparing-releases.md#on-githubs-arm64-machines) says how to start
  it and how to publish a run.
- `tools/results_page.py` makes the data of the results page from the raw files. No number on the page is typed by hand.
- Comments for the functions, fields and phases that had none.
- [docs/05](docs/05-lola-internals.md): how LoLa moves a sample (slots, the 64-bit status word,
  notifications, discovery, mixed criticality, crash recovery), checked against communication 0.7.0.

### Fixed

- The published maxima were the median of the five repetitions' maxima. The maximum is now the largest of all
  repetitions.
- Percentiles without enough samples are no longer reported. The p99.9 of the full echo at 10 MiB was the
  maximum of about 640 samples.
- The published data file gave 5 iterations for every two-process value. That was the number of repetitions.
- "One-way" values were half the round trip. The benchmark now reports the round trip and both directions,
  and the published values were converted back to round trips.
- The docs and the results page said that LoLa 0.1.1 notifies other processes through POSIX message queues. It
  uses Unix domain sockets, like the later versions.
- In one process the Master's receive handler could wait for its own lock, in a test for more than a
  millisecond. That wait counted as latency and could become the maximum. The handler now releases the lock
  before it wakes the benchmark thread ([docs/03](docs/03-benchmark-design.md), section 11).
- The Reflector's main thread no longer wakes up ten times per second on the measured CPU.
- In two processes the Reflector exits with an error if it failed to answer a ping, and `run_benchmark.sh`
  checks it. Until now only the one-process mode did.
- A run without sudo after one with sudo failed, because mw::com cannot replace root's files in `/dev/shm`.
  `run_benchmark.sh` removes them.
- With `BENCH_LISTENERS`, one listener crashed if the user id was 1001 to 1007, which is the case on GitHub's machines:
  it had the same application id as the Reflector. The script did not notice that a listener had died, so the smoke
  test passed anyway. Both are fixed ([docs/02](docs/02-mw-com-api-cheatsheet.md) explains the application ids). No
  published number is affected, because no published run had listeners.
- A failed assertion inside S-CORE ended the benchmark without a word. It now prints which one it was.

### Changed

- `run_benchmark.sh` no longer runs the benchmark as root. It asks for sudo once, to raise its own limits for
  real-time priority and locked memory. It also warns when the machine is still busy, for example after a build.
- The clock stops when the application holds the sample, one `GetNewSamples()` call later than before.
  Round trips are about 2 % longer than with the old benchmark, so do not compare new numbers with old ones at
  that precision.
- The counters `oneway_*` and `jitter_*` are gone, see `rtt_*` in the README. `summarise_results.py` still reads
  old result files. Its command line has changed: the files of a run now follow its `--label`.
- The README explains that the files left in `/dev/shm` come from LoLa's crash recovery: shared memory
  is only deleted when no reader is connected.
- **S-CORE platform release v1.0.0** instead of v0.10.0: `score_communication` 0.6.0 → 0.7.0,
  `score_baselibs` 0.2.17 → 0.3.0, the versions in `known_good.json` of
  [reference_integration v1.0.0](https://github.com/eclipse-score/reference_integration/releases/tag/v1.0.0).
- `rules_python` 1.8.5 → 1.9.0, the version communication 0.7.0 resolves to. `platforms` and
  `rules_cc` stay where they were.
- Bazel 8.6.0 → 8.8.2, the version reference_integration uses. communication 0.7.0 supports 8.6.0
  to 8.8.2; Bazel 9 is not supported.
- VS Code validates the manifest against the 0.7.0 schema. It only adds an optional `e2e` block, so
  the manifest needed no change.
- [docs/02](docs/02-mw-com-api-cheatsheet.md) is checked against 0.7.0; its version table has a
  0.7.0 column.
- No code change was needed. 0.7.0 removes `InitializeRuntime(argc, argv)` and the template
  overload of `InstanceSpecifier::Create`; the benchmark already used `RuntimeConfiguration{Path}`
  and `Create(std::string&&)`. The comments now say so.
- README rewritten in plainer English, with Windows + WSL 2 as the main way to get started.
- Built and smoke-tested in WSL 2 (Ubuntu 26.04, GCC 15.2, Bazel 8.8.2): both topologies complete,
  no failed echoes, and `BM_PingPong_NoFill` still fits O(1). WSL numbers are not measurements.

### Removed

- The `rules_boost` and `trlc` overrides in `MODULE.bazel`. communication 0.7.0 takes Boost from
  the registry's `boost.*` modules and asks for `trlc` 3.1.2, which is in the Bazel Central Registry.
  This also removes the one dependency that followed a moving branch (`rules_boost` master), so two
  builds of the same commit now get the same sources.

## 2026-11-14

### Changed

- **S-CORE platform release v0.10.0** instead of v0.5.0-alpha: `score_communication` 0.1.1 → 0.6.0,
  `score_baselibs` 0.1.3 → 0.2.17, the versions in `known_good.json` of
  [reference_integration v0.10.0](https://github.com/eclipse-score/reference_integration/releases/tag/v0.10.0).
  The versions now follow reference_integration rather than scrample.
- `platforms` 1.1.0, `rules_cc` 0.2.25 and `rules_python` 1.8.5, the versions communication 0.6.0
  resolves to anyway.
- `trlc` override moved to the commit reference_integration uses. `score_tooling` 3.x needs
  `subrule_trlc_image_stage`, which trlc 2.0.2 does not have; the old commit failed the build during
  analysis.
- Bazel flags that moved upstream: `use_typedshmd` now lives in `score_communication`, and the
  tracing stub is selected in `score_baselibs` (`generic_trace_library:implementation`).
- The benchmark starts the runtime with `InitializeRuntime(RuntimeConfiguration{Path{manifest}})`.
  The `(argc, argv)` overload it used is deprecated since 0.5.0 and its `score::StringLiteral`
  argument type no longer exists. The new call compiles against 0.1.1 and 0.6.0 alike.
- VS Code validates the manifest against `mw_com_config_schema.json` of communication 0.6.0 (the
  0.1.1 schema file no longer exists). The manifest itself needed no change.
- [docs/02](docs/02-mw-com-api-cheatsheet.md) is checked against 0.6.0 and has a new section,
  *What changed since 0.1.1*.

### Fixed

- Linking on Ubuntu 26.10: `rules_cc` 0.2.25 wraps every archive in `--start-lib`/`--end-lib`, and
  GNU ld 2.47 crashes with a segmentation fault on them. `--config=host` now sets
  `--features=-supports_start_end_lib`.

### Removed

- The `<algorithm>` force-include for GCC 15: `score_baselibs` 0.2.17 builds without it.
- `--@score_baselibs//score/json:base_library=nlohmann`: deprecated in baselibs 0.2.17 and without
  effect (vaJson is the only parser).

### Measured (first A/B pass, provisional)

Same laptop as the 2026-11-11 run, cores 2 and 3 pinned with `taskset`, normal scheduler,
performance governor, 5 repetitions, versions alternated. Medians over the repetitions.

| | v0.5.0-alpha (comm 0.1.1) | v0.10.0 (comm 0.6.0) |
|---|---|---|
| `BM_PingPong_NoFill`, one process, round trip | 6.6–6.8 µs | 5.1 µs (−23 %, every payload size) |
| `BM_PingPong_NoFill`, two processes, round trip | 13.2–15.7 µs | 12.6–13.1 µs |
| one-way p50, two processes | 6.4–6.7 µs | 6.1–6.2 µs |

Both versions stay flat from 64 B to 10 MiB. Two-process tails (p99.9) and `BM_PingPong_FullEcho`
at 2–10 MiB across two processes moved in both directions between runs; the second pass decides
whether those differences are real.

## 2026-11-11

### Added

- [Results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) on GitHub Pages: the
  first native Linux run (Ryzen 9 7940HS, pinned cores, normal scheduler) with charts and a
  commented walk-through, built from `site/` by `.github/workflows/pages.yml`.
- `tools/summarise_results.py`: condenses Google Benchmark JSON into the page's data file and into
  Markdown tables for the results log.
- First entry in the [results log](docs/results-log.md).
- "Learning note" comments throughout `pingpong_bench.cpp`, with a suggested reading order.

### Fixed

- Build on GCC 15 (Ubuntu 25.10 and later) through an `<algorithm>` force-include.

## 2026-11-10

### Added

- The ping-pong benchmark for `score::mw::com`: Master and Reflector in one process or two,
  payloads from 64 B to 10 MiB, one-way latency percentiles, jitter and closed-loop throughput.
- `BM_PingPong_NoFill`, which separates the transfer from the cache effects of writing the payload.
- Knowledge base: [zero-copy IPC](docs/01-zero-copy-ipc.md), [mw::com API](docs/02-mw-com-api-cheatsheet.md),
  [benchmark design](docs/03-benchmark-design.md) and [Linux real-time tuning](docs/04-linux-realtime-tuning.md).
- `run_benchmark.sh` for pinned `SCHED_FIFO` runs, CI build and smoke test, dev container and
  WSL 2 instructions.

### Fixed

- Receive handlers are serialised: mw::com dispatches notifications on two worker threads, so a
  handler could overlap with itself and lose samples. The benchmark thread is woken only after
  `GetNewSamples()` returns.
- GCC's `maybe-uninitialized` false positive in optimised builds stays a warning.
