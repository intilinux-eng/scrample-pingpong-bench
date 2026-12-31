# Changelog

What changed in this repository, newest first, and what comes next. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). There are no versions, so the entries are dated. Measured numbers
are in the [results log](docs/results-log.md).

## What comes next

- **Lost notifications after a crash,** one of the [known issues](docs/running.md#known-issues). The next steps are to find the
  cause in LoLa and to report it.
- **A quicker wake-up.** A futex wakes up another process faster than the Unix domain socket that LoLa uses. By how much is in
  the [results log](docs/results-log.md). To be discussed with the maintainers: there may be good reasons for the socket.
- **Upstream.** [eclipse-score/scrample](https://github.com/eclipse-score/scrample) still uses S-CORE v0.5.0-alpha. The plan is
  to ask on the S-CORE channels whether it is still maintained, and then to offer the update and the fixes found here.

## 2026-12-31

### Added

- **New releases are measured automatically.** Every Monday the workflow `measure` looks for a new release of
  `score_communication`, measures it on six ARM64 machines and opens a pull request with the results.
  [docs/06](docs/06-comparing-releases.md#when-a-new-release-comes-out) explains the steps. New tools: `tools/new_release.py`
  finds the release and switches to it, `tools/publish_run.py` adds a run to the page, the README and the results log.
- **Every release from 0.1.1 to 0.8.0 is measured,** eleven of them. Only 0.1.3 is missing, because it was withdrawn. Polling
  got faster in three steps, with 0.1.2, 0.2.0 and 0.3.0. The three changes in mw::com behind them were found and measured on
  their own. The [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/#releases) shows them, and
  [docs/06](docs/06-comparing-releases.md#down-to-a-single-change) says how to do that for any other change.
- The results page has a chart with all these releases.
- The workflow `measure` can measure all releases in one run. `tools/ab.py` and `tools/measure.sh` take the names of releases.
- The workflow `old releases` checks that the benchmark still builds and runs with every release in the list.
- A [GitHub release](https://github.com/intilinux-eng/scrample-pingpong-bench/releases) for every run, with its raw files.
- A test compares all published numbers with the raw files, and the text with what the numbers show.

### Changed

- The releases are called by the version of `score_communication`, the module with mw::com, for example 0.7.0. Until now it was
  the name of the S-CORE release, v1.0.0. But new versions of the module come out before there is an S-CORE release with them.
- A run measures three releases: the first one, the one before the newest, and the newest. Or all of them, on request.
- What the README and the page say about the newest release comes from all machines that have ever measured it.
- The label `measure` does not start a measurement any more. *Run workflow* works for every branch.

## 2026-12-30

### Added

- **One way to measure for all published results.** [`tools/measure.sh`](tools/measure.sh) measures everything, and the workflow
  `measure` runs it on several of GitHub's ARM64 machines that have the same processor.
  [docs/06](docs/06-comparing-releases.md) explains the method and how to publish a run.
- **Results for ARM64** with S-CORE v1.0.0, v0.10.0 and v0.5.0-alpha: in the README, in the
  [results log](docs/results-log.md), and on a new [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/)
  that explains them in plain words. No number on the page is typed by hand, `tools/results_page.py` calculates them from
  the raw files.
- `tools/ab.py` builds several S-CORE releases with the same benchmark, measures them in alternated rounds and prints the
  differences with confidence intervals.
- `ipc_baseline_bench`: the same ping-pong without mw::com, over a futex, over a Unix domain socket with the system calls that
  LoLa makes, and with polling. It shows how much of a round trip is the kernel.
- `--reception=polling`: both sides call `GetNewSamples()` in a loop instead of registering a receive handler.
- More subscribers: `--listeners=N` in the Reflector's process, `--role=listener` in processes of their own, with
  `etc/mw_com_config_fanout.json`.
- Each direction is measured on its own. The Reflector puts its timestamps into the pong. New counters: `ping_*`, `pong_*`,
  `turnaround_*`, and `send_call_*` for how long `Send()` keeps the sender busy.
- Every result says on which CPUs the threads ran (`cpus 2 > 3 > 2`) and how many messages went from one CPU to another.
- The result file describes the machine: processor, kernel, scheduler, isolated CPUs, governor, clock source, compiler, locked
  memory, S-CORE versions, commit.
- `run_benchmark.sh`: `BENCH_TOOL`, `BENCH_RECEPTION`, `BENCH_LISTENERS`, `BENCH_SCHED` and others, see
  [docs/running.md](docs/running.md#with-real-time-settings).
- Tests for the statistics and the tools, and a smoke test of every mode in CI, on x86-64 and on ARM64.
- A failed assertion inside S-CORE used to end the benchmark without a word. It now prints which one it was.
- A `NOTICE` file, which the licence headers refer to.

### Changed

- `run_benchmark.sh` no longer runs the benchmark as root. It asks for sudo once, to raise its own limits for real-time
  priority and locked memory. It also warns when the machine is still busy, for example after a build.
- The clock stops when the application holds the sample, one `GetNewSamples()` call later than before. With polling there is no
  receive handler, so that is the only point that both modes have.
- The counters `oneway_*` and `jitter_*` are gone, see `rtt_*`, `ping_*` and `pong_*` in
  [docs/running.md](docs/running.md#reading-the-output).
- The README is short: the results, how they were tested and on which hardware, and how to start. The rest has pages of its
  own, [docs/running.md](docs/running.md) and [docs/windows-wsl2.md](docs/windows-wsl2.md).

### Removed

- All results from my own hardware, and everything that was needed to publish them.

### Fixed

- The maximum is the largest one of all repetitions, no longer the median of their maxima.
- A percentile without enough samples is no longer reported. The p99.9 of the full echo at 10 MiB was really the maximum.
- "One-way" values were half the round trip. Now both directions are measured.
- In one process the Master's receive handler could wait for its own lock. That wait counted as latency and could become the
  maximum. The handler now releases the lock before it wakes the benchmark thread
  ([docs/03](docs/03-benchmark-design.md), section 11).
- The Reflector's main thread no longer wakes up ten times per second on the measured CPU.
- With `BENCH_LISTENERS`, one listener crashed if the user id was 1001 to 1007, because it had the same application id as the
  Reflector ([docs/02](docs/02-mw-com-api-cheatsheet.md) explains these ids).
- `run_benchmark.sh` fails if the Reflector or a listener did not end well. Until now it did not notice.
- A run without sudo after one with sudo failed, because mw::com cannot replace root's files in `/dev/shm`.
  `run_benchmark.sh` removes them.
- The notes said that LoLa 0.1.1 notifies other processes through POSIX message queues. It uses Unix domain sockets, like the
  later versions.

## 2026-12-21

### Added

- [docs/05](docs/05-lola-internals.md): how LoLa moves a sample (slots, the 64-bit status word, notifications, discovery, mixed
  criticality, crash recovery), checked against communication 0.7.0.

### Changed

- **S-CORE platform release v1.0.0** instead of v0.10.0: `score_communication` 0.6.0 → 0.7.0, `score_baselibs` 0.2.17 → 0.3.0,
  the versions in `known_good.json` of
  [reference_integration v1.0.0](https://github.com/eclipse-score/reference_integration/releases/tag/v1.0.0). The benchmark
  needed no change. [docs/02](docs/02-mw-com-api-cheatsheet.md#what-changed-since-011) lists what is different.
- Bazel 8.6.0 → 8.8.2, the version reference_integration uses. communication 0.7.0 supports 8.6.0 to 8.8.2, but not Bazel 9.
- `rules_python` 1.8.5 → 1.9.0, the version communication 0.7.0 resolves to.
- VS Code validates the manifest against the 0.7.0 schema.
- README in plainer English. It explains that the files left in `/dev/shm` come from LoLa's crash recovery.

### Removed

- The `rules_boost` and `trlc` overrides in `MODULE.bazel`. communication 0.7.0 takes both from the Bazel Central Registry.
  `rules_boost` followed a moving branch, so only now two builds of the same commit get the same sources.

## 2026-11-14

### Changed

- **S-CORE platform release v0.10.0** instead of v0.5.0-alpha: `score_communication` 0.1.1 → 0.6.0, `score_baselibs`
  0.1.3 → 0.2.17, the versions in `known_good.json` of
  [reference_integration v0.10.0](https://github.com/eclipse-score/reference_integration/releases/tag/v0.10.0). The versions
  now follow reference_integration rather than scrample.
- The benchmark starts the runtime with `InitializeRuntime(RuntimeConfiguration{Path{manifest}})`, which compiles against
  every version. The `(argc, argv)` overload is deprecated since 0.5.0.
- `platforms` 1.1.0, `rules_cc` 0.2.25 and `rules_python` 1.8.5, the versions communication 0.6.0 resolves to. `trlc` from the
  commit that reference_integration uses, because `score_tooling` 3.x needs it.
- Bazel flags that moved upstream: `use_typedshmd` and the tracing stub, see `.bazelrc`.

### Fixed

- Linking on Ubuntu 26.10: GNU ld 2.47 crashes on archives that `rules_cc` 0.2.25 wraps in `--start-lib`/`--end-lib`.
  `--config=host` turns that off.

### Removed

- The `<algorithm>` force-include for GCC 15 and a flag for the JSON parser. `score_baselibs` 0.2.17 needs neither.

## 2026-11-11

### Added

- A results page on GitHub Pages, built from `site/` by `.github/workflows/pages.yml`, and the
  [results log](docs/results-log.md).
- `tools/summarise_results.py`: makes Markdown tables from the JSON of Google Benchmark.
- "Learning note" comments throughout `pingpong_bench.cpp`, with a suggested reading order.

### Fixed

- Build on GCC 15 (Ubuntu 25.10 and later).

## 2026-11-10

### Added

- The ping-pong benchmark for `score::mw::com`: Master and Reflector in one process or two, payloads from 64 B to 10 MiB.
- `BM_PingPong_NoFill`, which separates the transfer from the cache effects of writing the payload.
- Notes: [zero-copy IPC](docs/01-zero-copy-ipc.md), [mw::com API](docs/02-mw-com-api-cheatsheet.md),
  [benchmark design](docs/03-benchmark-design.md) and [Linux real-time tuning](docs/04-linux-realtime-tuning.md).
- `run_benchmark.sh` for pinned `SCHED_FIFO` runs, CI build and smoke test, dev container and WSL 2 instructions.

### Fixed

- Receive handlers are serialised: mw::com dispatches notifications on two worker threads, so a handler could overlap with
  itself and lose samples.
