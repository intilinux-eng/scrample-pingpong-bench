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

An example. In a virtual machine, from v0.5.0-alpha to v0.10.0:

| Configuration | v0.5.0-alpha | v0.10.0 | Difference | Change |
|---|---|---|---|---|
| `split-polling` | 3.05 µs | 1.13 µs | −1.9 µs | −62.7 % (−63.1 … −62.4) |
| `split-handler` | 32.6 µs | 30.1 µs | −2.5 µs | −7.4 % (−7.9 … −6.8) |
| `single-handler` | 28.2 µs | 25.5 µs | −2.7 µs | −9.8 % (−10.1 … −9.4) |

(p50 of the round trip, `BM_PingPong_NoFill`, mean over all sizes, 12 rounds, 2 vCPUs, GCC 13.) The
percentages look unrelated, but in microseconds the three are close. Most of the gain is in the data path, and
a profile shows what it is: [05](05-lola-internals.md#receiving). These are figures from a virtual machine. They
show the method and suggest an explanation, they are not a performance claim.

## On GitHub's machines, also ARM64

The workflow [compare releases](../.github/workflows/compare-releases.yml) does all of this on GitHub's x86-64 and
ARM64 machines, in about half an hour. Start it by hand from the Actions page, or give a pull request the label
`compare releases`. The tables are in the summary of the run, all results in its artifacts.

These are shared virtual machines. The *changes* in the tables mean something, because the releases take turns
and the intervals show the noise. The times in microseconds are not performance results.

**v0.5.0-alpha on ARM64** needs help, because its `score_baselibs` links an x86-64 `libacl` on every machine. The
later releases do not have this problem. Install `libacl1-dev` and let Bazel use that one instead:

```bash
echo "common --override_repository=score_baselibs++_repo_rules+acl-deb=$PWD/tools/system_acl" >> user.bazelrc
```

`user.bazelrc` holds the Bazel settings of one machine and is not under version control. `build` gives the older
releases a copy of it.

## Publishing a comparison

```bash
tools/ab.py compare ab/runs/<time> --publish site/data/raw/ab_<date>.json
```

writes all results of the run into one file, without the host name and the path of the executable.
`tools/ab.py compare site/data/raw/ab_<date>.json` prints the same tables from it, so anyone can check them.
