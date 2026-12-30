# 06 Comparing S-CORE releases: how the published numbers are made

Is `score::mw::com` faster in the new release? Two runs and a look at both numbers do not answer that.
Between two runs of the *same* program the median easily moves by a few percent: the machine is warmer,
the memory is laid out differently, something else was running. This note explains how the releases are measured so that
real differences can be told from noise, how to read the tables, and how to publish a new run.

| S-CORE release | `score_communication` | `score_baselibs` |
|---|---|---|
| v0.5.0-alpha | 0.1.1 | 0.1.3 |
| v0.10.0 | 0.6.0 | 0.2.17 |
| v1.0.0 | 0.7.0 | 0.3.0 |

## One way for all published numbers

Numbers can only be compared if they were made in the same way. So there is one way, and nothing else is published:

- **One script**, [`tools/measure.sh`](../tools/measure.sh). It has no options. It builds every release, measures them in
  turns, and then runs all tests with the newest one and the same exchange without mw::com.
- **One kind of machine**: GitHub's ARM64 machines with an Arm Neoverse N2 and 4 CPUs. GitHub also has some with a newer
  processor and does not let you choose. The [workflow](../.github/workflows/measure.yml) looks first and does not measure on
  another processor. `tools/results_page.py` refuses results that do not belong together.
- **Several machines at once**, at least three. A single one may have quirks. A difference that all of them show is not a
  quirk. All machines of a run are published, not only the nice ones. The charts show the median of them.

These are virtual machines that share a computer with others. The *changes* between releases mean something there, because
the releases take turns and the intervals show the noise. The times in microseconds are only a rough guide, and the slowest
round trips mean nothing.

## The method

`tools/ab.py` does the comparison. `tools/measure.sh` uses it with its default settings.

**Same benchmark for every release.** `tools/ab_versions.txt` names, for each release, the commit of this
repository that pins it. `build` takes the Bazel files from there and `src/benchmark/` from the working
tree. Otherwise a change in the benchmark would look like a change in the middleware.

**Alternated rounds.** Every round measures each release once, and the order changes from round to round:
A B C, then B C A, then C A B, then the same backwards. After six rounds each of three releases has been in
each position twice and has followed each other one twice. A machine that slowly warms up slows all of them
down equally. Measuring all of A and then all of B would blame B for it. A run has twelve rounds.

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
| NoFill | 64 B | 25.16 µs | −9.7 % (−12.7 … −6.5) | −7.8 % (−12.7 … −2.5) |
```

This is from machine 1 of the published run, two processes that sleep. The reference is given in microseconds, the others
as a change against it: v0.10.0 is 9.7 % faster, and the data are compatible with anything from 6.5 % to 12.7 %. `≈` means
that zero lies inside the interval: **no difference was shown.** That is not the same as "they are equal". The width of the
interval says how large a difference could still be hiding.

- One comparison in twenty shows a difference that is not there. A single row out of 21 proves little. Look
  for a pattern over the payload sizes, at the row "all sizes", or at the other machines.
- The changes of two releases against the reference can be compared by eye only if their intervals are far
  apart. The results page therefore also has the direct step from the release before.

## Finding out where a difference comes from

The configurations separate the layers of the middleware:

- **Two processes, polling:** no system calls. What changes here is LoLa's own work in shared memory.
- **Two processes, sleeping:** the same, plus the notification that wakes up the other process. If it changes by the same
  number of *microseconds* as polling did, the notification itself has not changed.

In the published run, from v0.5.0-alpha to v1.0.0, all machines together:

| Round trip | v0.5.0-alpha | v1.0.0 | Saved | Change |
|---|---|---|---|---|
| Two processes, polling | 2.29 µs | 1.04 µs | 1.2 µs | −54.4 % (−55.4 … −53.4) |
| Two processes, sleeping | 24.7 µs | 23.5 µs | 1.2 µs | −7.3 % (−10.4 … −4.0) |
| One process, sleeping | 18.4 µs | 16.8 µs | 1.6 µs | −8.3 % (−10.4 … −6.2) |

The percentages look unrelated, but in microseconds the three are close. So most of the gain is in the part that they have in
common, the data path. A profile shows what it is: [05](05-lola-internals.md#receiving).

Every value that the benchmark records can be compared in this way, also from the published files:

```bash
tools/ab.py compare site/data/raw/2026-12-30/machine-1/releases.json --metric turnaround_p50_ns --metric send_call_p50_ns
```

`turnaround` is `Allocate()` plus a header, without any communication. `send_call` is how long `Send()` keeps the sender busy.

## Measure

**Start it.** On GitHub open *Actions*, *measure*, *Run workflow*. Or give a pull request the label `measure`. To repeat it
there, take the label off and put it on again. It takes about half an hour and costs nothing in a public repository, so it
works in a fork too. The tables are in the summary of the run. A machine with another processor says "Not measured" and
stops at once. If fewer than three machines have measured, start it again.

**Publish it.** `gh` is the command-line tool of GitHub:

```bash
run=…                                    # the number in the address of the run's page
raw=site/data/raw/$(date +%F)

# 1. The raw files of all machines, numbered from 1
gh run download "$run" --dir "ab/runs/$run"
number=0
for machine in "ab/runs/$run"/machine-*; do
  number=$((number + 1))
  mkdir -p "$raw/machine-$number"
  cp "$machine"/publish/*.json "$raw/machine-$number/"
done

# 2. The data of the results page. This also prints the entry for docs/results-log.md
tools/results_page.py "$raw"/machine-* --out site/data/results.json
```

3. Open `site/index.html` in a browser. All numbers on the page come from the data, but the sentences around them do not. Read
   them once and check that they are still true.
4. Put the printed entry at the top of the [results log](results-log.md) and add what you observed.
5. In the README, replace the table with the results by the first table of the entry. Check the table "How it was tested" and
   the sentences too.

**A new S-CORE release.** Update `MODULE.bazel`, check that the benchmark still builds, and add a line to
`tools/ab_versions.txt`. Then measure.

## Trying something out on your own machine

The same tools run on any Linux machine. That is good for checking an idea quickly, or for looking at one configuration
only. Such numbers stay with you: they do not belong next to the published ones.

```bash
tools/ab.py build                                       # compile every release in tools/ab_versions.txt into ab/bin/
tools/ab.py run --config split-polling --rounds 6       # measure them in turns
tools/ab.py compare ab/runs/<time>                      # tables with confidence intervals
```

- `run` starts `src/benchmark/run_benchmark.sh` for every measurement, so its settings (`BENCH_CORES`, `BENCH_SCHED`, ...)
  apply here too. Before the first round it waits until the load average is below 1, five minutes at most (`--settle`),
  because a build leaves the machine busy for a while.
- **Test the setup first** by giving the same executable two names, with `--binary a=<path> --binary b=<path>`. If that shows a
  clear pattern of differences, the machine is not ready. [04](04-linux-realtime-tuning.md) says how to prepare it.
- `--binary` also compares two releases directly, or a release with your own change.
- **On ARM64, v0.5.0-alpha needs help**, because its `score_baselibs` links an x86-64 `libacl` on every machine. The workflow
  takes care of it. On your own machine install `libacl1-dev` and let Bazel use that one instead:

  ```bash
  echo "common --override_repository=score_baselibs++_repo_rules+acl-deb=$PWD/tools/system_acl" >> user.bazelrc
  ```

  `user.bazelrc` holds the Bazel settings of one machine and is not under version control. `build` gives the older
  releases a copy of it.
