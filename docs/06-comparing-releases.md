# 06 Comparing releases: how the published numbers are made

Is `score::mw::com` faster in the new release? Two runs and a look at both numbers do not answer that.
Between two runs of the *same* program the median easily moves by a few percent: the machine is warmer,
the memory is laid out differently, something else was running. This note explains what happens when a new release comes
out, how the releases are measured so that real differences can be told from noise, and how to read the tables.

mw::com is part of the S-CORE module `score_communication`, so "release" means a release of that module here.
[`tools/ab_versions.txt`](../tools/ab_versions.txt) has all that were measured, with the S-CORE releases that contain them.

## When a new release comes out

Nobody has to do anything. Every Monday the workflow [`measure`](../.github/workflows/measure.yml) goes through three steps:

1. **Look.** [`tools/new_release.py`](../tools/new_release.py) asks the Bazel registry of S-CORE for a release that was not
   measured yet. Usually there is none, and that was it. If there are several, they get their turn one after the other.
2. **Measure.** Six of GitHub's ARM64 machines build the releases and measure them. That takes about half an hour.
3. **Publish.** [`tools/publish_run.py`](../tools/publish_run.py) adds the raw files, calculates the data of the results page,
   fills the new numbers into the README and writes an entry into the [results log](results-log.md). All this becomes a pull
   request. If the repository does not allow workflows to open one, it becomes an issue with a link that does.

Then a human reads it and merges it. That puts the results online, and the workflow
[`release`](../.github/workflows/release.yml) keeps the raw files in a GitHub release.

- **The numbers in the text change by themselves, the sentences do not.** So the tool knows what the sentences claim, for
  example that the releases got faster. If the new numbers do not show that any more, the pull request says which sentence to
  change (`unsupported_statements()` in [`tools/results_page.py`](../tools/results_page.py)).
- **If it fails, there is an issue** with a link to the log, and a week later the workflow tries again. Most likely the new
  release has changed something that the benchmark uses. Then the benchmark has to be adapted, so that it builds with the new
  release and still with the older ones.
- **It costs nothing.** GitHub's standard machines are free for public repositories. No account and no key is needed.
- **GitHub stops looking after 60 days** without any activity in the repository. Merging a pull request is activity. To start
  it again, open *Actions*, *measure*, and enable the workflow.

## One way for all published numbers

Numbers can only be compared if they were made in the same way. So there is one way, and nothing else is published:

- **One script**, [`tools/measure.sh`](../tools/measure.sh). It builds three releases, measures them in turns, and then runs
  all tests with the newest one and the same exchange without mw::com. The only choice is to measure more releases.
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

**Three releases.** A run measures the newest release, the one before it, and the first one, 0.1.1. The one before shows what
the newest has changed. The first one connects all runs: every release was compared with it, on the same machine and at the
same time. That is what the chart with all releases on the results page is made of. Times in microseconds from different runs
do not belong into one chart, because one run may simply have got slower machines.

**Or all of them.** A run with every release in the list takes an hour and a half instead of half an hour. It is for looking
back, to see which release has changed what.

**Same benchmark for every release.** `tools/ab_versions.txt` names, for each release, the commit of this
repository that pins it. `build` takes the Bazel files from there and `src/benchmark/` from the working
tree. Otherwise a change in the benchmark would look like a change in the middleware. When the benchmark changes, the workflow
[`old releases`](../.github/workflows/old-releases.yml) checks that it still builds and runs with all of them.

**Alternated rounds.** Every round measures each release once, and the order changes from round to round:
A B C, then B C A, then C A B, then the same backwards. After six rounds each of the three releases has been in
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
| Benchmark | Payload | 0.1.1 | 0.6.0 | 0.7.0 |
| NoFill | 64 B | 25.16 µs | −9.7 % (−12.7 … −6.5) | −7.8 % (−12.7 … −2.5) |
```

This is from machine 1 of the run of 30 December 2026, two processes that sleep. The reference is given in microseconds, the
others as a change against it: 0.6.0 is 9.7 % faster, and the data are compatible with anything from 6.5 % to 12.7 %. `≈` means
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

In the run of 30 December 2026, from 0.1.1 to 0.7.0, all machines together:

| Round trip | 0.1.1 | 0.7.0 | Saved | Change |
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

### Down to a single change

A release has hundreds of changes. Once the release is known and there is a suspect, the suspect can be measured on its own:
the code of `score_communication` right before it and right after it, as if they were two releases. That is how the three
changes behind the speed-up were found ([05](05-lola-internals.md#receiving)).

1. For each of the two make a commit in this repository in which `MODULE.bazel` selects it, and then go back:

   ```python
   bazel_dep(name = "score_communication", version = "8aa05cde")
   git_override(
       module_name = "score_communication",
       commit = "8aa05cdeef5a5231c76b7d2360a452213f1e21ed",
       remote = "https://github.com/eclipse-score/communication.git",
   )
   ```

2. Put the two into `tools/ab_versions.txt` instead of the releases, the earlier one first. The name is the version from
   `MODULE.bazel`, and then comes the commit of this repository:

   ```text
   406aaef0  b51144d
   8aa05cde  3561794
   ```

3. Run `tools/ab.py build all` and `tools/ab.py run all`, as described [below](#trying-something-out-on-your-own-machine).

## Starting it by hand

On GitHub open *Actions*, *measure*, *Run workflow*, and choose what to measure:

- **a new release, if there is one:** what happens every Monday, but right away.
- **the same releases again:** for example after a change in the benchmark.
- **all releases:** every one in `tools/ab_versions.txt`.

The results become a pull request against the branch that you choose there. A machine with another processor says "Not
measured" and stops at once.

It works in a fork too. There you have to enable the workflows first, under *Actions*.

The same without the workflow, from the results of machines that have run `tools/measure.sh`:

```bash
tools/new_release.py --use 0.8.0            # only for a new release: changes MODULE.bazel and tools/ab_versions.txt
tools/publish_run.py ab/runs/<folder>       # a folder with the results in machine-1, machine-2, ...
```

If you change a sentence or a calculation, `tools/results_page.py` makes the data of the page and the numbers in the README
again. A test compares them with the raw files, so nobody can change a number by hand without being noticed.

## Trying something out on your own machine

The same tools run on any Linux machine. That is good for checking an idea quickly, or for looking at one configuration
only. Such numbers stay with you: they do not belong next to the published ones.

```bash
tools/ab.py build                                       # compile the three releases into ab/bin/
tools/ab.py run --config split-polling --rounds 6       # measure them in turns
tools/ab.py compare ab/runs/<time>                      # tables with confidence intervals
```

- `run` starts `src/benchmark/run_benchmark.sh` for every measurement, so its settings (`BENCH_CORES`, `BENCH_SCHED`, ...)
  apply here too. Before the first round it waits until the load average is below 1, five minutes at most (`--settle`),
  because a build leaves the machine busy for a while.
- **Test the setup first** by giving the same executable two names, with `--binary a=<path> --binary b=<path>`. If that shows a
  clear pattern of differences, the machine is not ready. [04](04-linux-realtime-tuning.md) says how to prepare it.
- `build` and `run` also take the names of other releases, such as `tools/ab.py build 0.1.1 0.6.0`, or `all`. The first one is
  the reference. With `--binary` you can compare any two executables, for example one with your own change.
- **On ARM64, release 0.1.1 needs help**, because its `score_baselibs` links an x86-64 `libacl` on every machine. The workflow
  takes care of it. On your own machine install `libacl1-dev` and let Bazel use that one instead:

  ```bash
  echo "common --override_repository=score_baselibs++_repo_rules+acl-deb=$PWD/tools/system_acl" >> user.bazelrc
  ```

  `user.bazelrc` holds the Bazel settings of one machine and is not under version control. `build` gives the older
  releases a copy of it.
