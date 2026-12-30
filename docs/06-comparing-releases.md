# 06 Comparing S-CORE releases

Is `score::mw::com` faster in the new release? Two runs and a look at both numbers do not answer that.
Between two runs of the *same* program the median easily moves by a few percent: the machine is warmer,
the memory is laid out differently, something else was running. `tools/ab.py` measures the releases in a way
that takes this into account and says which differences are larger than the noise.

## How to use it

```bash
tools/ab.py build                       # compile every release in tools/ab_versions.txt into ab/bin/
tools/ab.py run                         # measure them in alternated rounds, about a quarter of an hour
tools/ab.py compare ab/runs/<time>      # tables with confidence intervals
```

`run` starts `src/benchmark/run_benchmark.sh` for every measurement, so its settings (`BENCH_CORES`,
`BENCH_SCHED`, ...) apply here too. Prepare the machine as in [04](04-linux-realtime-tuning.md). Before the
first round it waits until the load average is below 1, five minutes at most (`--settle`), because a build leaves
the machine busy and hot for a while.

The first `build` takes a while, because each release is a Bazel workspace of its own with its own
dependencies. The two old releases need Bazel 8.6.0, which Bazelisk downloads by itself.

## The method

**Same benchmark for every release.** `tools/ab_versions.txt` names, for each release, the commit of this
repository that pins it. `build` takes the Bazel files from there and `src/benchmark/` from the working
tree. Otherwise a change in the benchmark would look like a change in the middleware.

**Alternated rounds.** Every round measures each release once, and the order changes from round to round:
A B C, then B C A, then C A B, then the same backwards. After six rounds each of three releases has been in
each position twice and has followed each other one twice. A machine that slowly warms up slows all of them
down equally. Measuring all of A and then all of B would blame B for it.

**Comparison within the round.** For each round the tool takes the ratio between a release and the
reference, the first one in the list. Whatever a whole round had in common cancels out.

**One round, one observation.** A run contains tens of thousands of round trips, but they all share the
state of the machine during that second. Treating them as independent would give absurdly narrow
intervals. The statistics therefore see one number per round and nothing else. For the same reason the row
"all sizes" first averages the payload sizes inside each round.

**Confidence intervals.** The interval comes from Student's t distribution on the logarithms of the
ratios. In a simulation with realistic noise it contained the true value in 95 % of the cases, as it should.
With occasional disturbed runs it became wider, not wrong. So noise can hide a difference, but it does not
invent one more often than the 5 % that a 95 % interval allows.

## Reading the tables

```text
| Benchmark | Payload | v0.5.0-alpha | v0.10.0 | v1.0.0 |
| NoFill | 64 B | 32.58 µs | -7.2 % (-8.1 … -6.3) | -8.4 % (-9.1 … -7.6) |
```

The reference is given in microseconds, the others as a change against it: v0.10.0 is 7.2 % faster, and
the data are compatible with anything from 6.3 % to 8.1 %. `≈` means that zero lies inside the interval:
**no difference was shown.** That is not the same as "they are equal". The width of the interval says how
large a difference could still be hiding.

- One comparison in twenty shows a difference that is not there. A single row out of 21 proves little. Look
  for a pattern over the payload sizes, or at the row "all sizes".
- The changes of two releases against the reference can be compared by eye only if their intervals are far
  apart. For a direct answer make one of them the reference:
  `tools/ab.py run --binary v0.10.0=ab/bin/v0.10.0/score_pingpong_bench --binary v1.0.0=ab/bin/v1.0.0/score_pingpong_bench`.
- **Test the setup first** by giving the same executable two names. If that shows a clear pattern of
  differences, the machine is not ready.

## Finding out where a difference comes from

`compare` can look at every value that the benchmark records, and the configurations separate the layers:

```bash
tools/ab.py run --config split-polling --config split-handler
tools/ab.py compare ab/runs/<time> --metric rtt_p50_ns --metric turnaround_p50_ns --metric send_call_p50_ns
```

- `split-polling` has no system calls. What changes there is LoLa's own work in shared memory.
- `split-handler` adds the notification. If it changes by the same number of *microseconds* as polling
  did, the notification itself has not changed.
- `turnaround` is `Allocate()` plus a header, without any communication.

An example. On an ARM64 machine of GitHub (machine 1 of the [published run](results-log.md)), from v0.5.0-alpha to v0.10.0:

| Configuration | v0.5.0-alpha | v0.10.0 | Difference | Change |
|---|---|---|---|---|
| `split-polling` | 1.99 µs | 1.02 µs | −1.0 µs | −49.5 % (−50.2 … −48.7) |
| `split-handler` | 18.8 µs | 17.7 µs | −1.1 µs | −6.0 % (−6.7 … −5.3) |
| `single-handler` | 16.0 µs | 14.7 µs | −1.2 µs | −7.8 % (−8.7 … −6.8) |

(p50 of the round trip, `BM_PingPong_NoFill`, mean over all sizes, 12 rounds.) The percentages look unrelated, but in
microseconds the three are close. So most of the gain is in the part that they have in common, the data path. A profile
shows what it is: [05](05-lola-internals.md#receiving).

## On GitHub's ARM64 machines

All published results come from the workflow [compare releases](../.github/workflows/compare-releases.yml). It does everything
above on three of GitHub's ARM64 machines at the same time, and runs all tests with the newest release as well. Three machines,
because a single one may have quirks. A difference that all three show is not a quirk. It takes about half an hour and costs
nothing in a public repository.

These are virtual machines that GitHub shares between many users. The *changes* between releases mean something there, because
the releases take turns and the intervals show the noise. The times in microseconds are only a rough guide, and the slowest
round trips mean nothing.

**Start it.** Open *Actions*, *compare releases*, *Run workflow*. Or give a pull request the label `compare releases`. To repeat
it there, take the label off and put it on again. The tables are in the summary of the run.

**Publish it.** `gh` is the command-line tool of GitHub. The number of the run is in the address of its page.

```bash
run=52732396299
date=2026-12-30

# 1. The raw files, a folder for each machine
for n in 1 2 3; do
  gh run download "$run" --name "arm64-machine-$n" --dir "ab/runs/$run-$n"
  mkdir -p "site/data/raw/${date}_arm64-$n"
  cp "ab/runs/$run-$n"/publish/*.json "site/data/raw/${date}_arm64-$n/"
done

# 2. The data of the results page. This also prints the tables for docs/results-log.md
tools/results_page.py site/data/raw/${date}_arm64-* --out site/data/arm64.json
```

3. Open `site/index.html` in a browser. All numbers on the page come from the data, but the sentences around them do not. Read
   them once and check that they are still true.
4. Add an entry to the [results log](results-log.md).

**v0.5.0-alpha on ARM64** needs help, because its `score_baselibs` links an x86-64 `libacl` on every machine. The later
releases do not have this problem. The workflow takes care of it. On an ARM64 machine of your own, install `libacl1-dev` and
let Bazel use that one instead:

```bash
echo "common --override_repository=score_baselibs++_repo_rules+acl-deb=$PWD/tools/system_acl" >> user.bazelrc
```

`user.bazelrc` holds the Bazel settings of one machine and is not under version control. `build` gives the older
releases a copy of it.

## Publishing a comparison from your own machine

```bash
tools/ab.py compare ab/runs/<time> --publish site/data/raw/ab_<date>.json
```

writes all results of the run into one file, without the host name and the path of the executable.
`tools/ab.py compare site/data/raw/ab_<date>.json` prints the same tables from it, so anyone can check them. The same works
with the `releases.json` of the runs on GitHub.
