# Results log

Every published run, newest first. A number without its context cannot be compared or trusted, so every entry says on which
machines it was measured and links to the raw files. All runs are made in the same way, with the same script on machines with
the same processor, so they can be compared with each other. [06](06-comparing-releases.md) explains the method and how a run
gets here. Its raw files are also in a [release on GitHub](https://github.com/intilinux-eng/scrample-pingpong-bench/releases).

How to read the numbers:

- **Changes between releases count.** The releases take turns on the same machine, and several machines do the same.
- **Times in microseconds are a rough guide.** Another kind of machine gives other times.
- **The slowest round trips mean nothing.** The machines are virtual and share a computer with others, who can cause them.

## 2026-12-31, Arm Neoverse N2: three single changes of communication

No releases this time, but the code of `score_communication` right before and right after three changes, to see what each of them
does on its own. [05](05-lola-internals.md#receiving) explains the changes, and
[06](06-comparing-releases.md#down-to-a-single-change) how they were measured.

| | |
|---|---|
| [7c2fbec6](https://github.com/eclipse-score/communication/commit/7c2fbec6db780ffb08d19849a7f5250f479e2b0e) | 0.1.1 without and with this commit on top, with score_baselibs 0.1.3 |
| [#218](https://github.com/eclipse-score/communication/pull/218) | `406aaef0` before and `8aa05cde` after it, with score_baselibs 0.2.5 |
| [#268](https://github.com/eclipse-score/communication/pull/268) | 0.2.1 before and `ec30cd28` after it, with score_baselibs 0.2.7 |
| Benchmark | commit `52ae6b3` for 7c2fbec6, `61efda6` for #218 and #268 |
| Machines | GitHub's ARM64 machines: 4 CPUs, Arm Neoverse N2. 5 of them for 7c2fbec6, 4 for #218 and #268 |
| Kernel | 7.0.0-1020-azure, isolated CPUs: none |
| Compiler | GCC 13.3.0, `-c opt` |
| Scheduler | one process, sleeping: SCHED_FIFO 99; two processes, sleeping: SCHED_FIFO 99; two processes, polling: SCHED_OTHER |
| Method | `tools/ab.py run all`: 12 rounds, at least 22,482 round trips for every value |
| Runs | [commit 7c2fbec6, 53010049425](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/53010049425); [pull requests 218 and 268, 53000984984](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/53000984984) |
| Raw data | [7c2fbec6](../site/data/changes/7c2fbec6), [#218 and #268](../site/data/changes/218-and-268) |

What each of the three has changed, all machines together:

| Change | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 7c2fbec6 | ≈ +0.4 % (−1.2 … +2.0) | ≈ −1.4 % (−3.6 … +0.7) | −10.5 % (−13.3 … −7.7) |
| #218 | −4.3 % (−4.8 … −3.9) | ≈ −2.3 % (−7.7 … +3.4) | −27.5 % (−29.8 … −25.2) |
| #268 | −4.1 % (−5.2 … −3.0) | ≈ −2.4 % (−5.8 … +1.1) | −19.2 % (−20.9 … −17.4) |

Each machine on its own, before and after the change:

**7c2fbec6**

| Machine | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 1 | 18.2 → 18.6 µs, +1.6 % (+0.5 … +2.7) | 25.1 → 23.7 µs, ≈ −3.8 % (−7.6 … +0.1) | 2.39 → 2.06 µs, −12.9 % (−14.8 … −11.1) |
| 2 | 20.4 → 20.0 µs, −1.8 % (−2.1 … −1.4) | 27.7 → 27.7 µs, ≈ −0.2 % (−4.4 … +4.1) | 2.39 → 2.09 µs, −11.9 % (−13.1 … −10.8) |
| 3 | 17.1 → 17.2 µs, ≈ +0.5 % (−0.1 … +1.2) | 22.1 → 22.6 µs, ≈ −1.1 % (−6.1 … +4.1) | 2.17 → 2.02 µs, −7.1 % (−8.8 … −5.4) |
| 4 | 18.3 → 18.5 µs, +1.3 % (+0.4 … +2.1) | 26.3 → 26.9 µs, ≈ +0.5 % (−5.9 … +7.3) | 2.34 → 2.07 µs, −9.9 % (−13.4 … −6.3) |
| 5 | 17.5 → 17.6 µs, ≈ +0.5 % (−0.3 … +1.3) | 23.9 → 23.0 µs, ≈ −2.5 % (−6.7 … +1.9) | 2.29 → 2.03 µs, −10.7 % (−12.9 … −8.4) |

**#218**

| Machine | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 1 | 17.9 → 17.0 µs, −4.7 % (−5.3 … −4.1) | 23.4 → 22.4 µs, −3.9 % (−6.8 … −0.9) | 1.98 → 1.40 µs, −29.6 % (−32.5 … −26.6) |
| 2 | 19.2 → 18.4 µs, −4.3 % (−4.8 … −3.9) | 25.2 → 26.1 µs, ≈ +2.6 % (−1.4 … +6.8) | 1.99 → 1.46 µs, −26.9 % (−28.1 … −25.7) |
| 4 | 19.3 → 18.5 µs, −4.4 % (−4.7 … −4.1) | 24.2 → 24.2 µs, ≈ −2.2 % (−5.4 … +1.1) | 2.02 → 1.47 µs, −27.1 % (−28.0 … −26.1) |
| 5 | 19.8 → 19.1 µs, −4.0 % (−4.3 … −3.6) | 25.1 → 23.7 µs, −5.5 % (−10.3 … −0.5) | 2.03 → 1.50 µs, −26.5 % (−28.2 … −24.7) |

**#268**

| Machine | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 1 | 17.2 → 16.6 µs, −3.3 % (−4.0 … −2.6) | 23.3 → 22.2 µs, −4.3 % (−7.0 … −1.4) | 1.38 → 1.13 µs, −19.5 % (−23.4 … −15.4) |
| 2 | 18.6 → 17.7 µs, −4.9 % (−5.3 … −4.6) | 26.3 → 25.1 µs, −4.2 % (−7.6 … −0.8) | 1.45 → 1.17 µs, −17.7 % (−19.6 … −15.8) |
| 4 | 18.7 → 17.9 µs, −4.2 % (−4.4 … −3.9) | 24.0 → 23.8 µs, ≈ −0.1 % (−2.4 … +2.3) | 1.47 → 1.19 µs, −19.1 % (−21.3 … −16.8) |
| 5 | 19.3 → 18.5 µs, −4.1 % (−4.5 … −3.7) | 24.7 → 24.3 µs, ≈ −1.0 % (−4.3 … +2.3) | 1.51 → 1.20 µs, −20.3 % (−21.6 … −19.0) |

### Observations

- **All three show on every single machine** when polling, where nothing but the data path is left.
- **#218 and #268 explain the whole step of their releases.** Release 0.2.0 is 28.5 % faster than the one before (−30.5 … −26.5), and
  #218 alone makes 27.5 %. Release 0.3.0 is 17.6 % faster (−19.0 … −16.1), and #268 alone makes 19.2 %.
- **7c2fbec6 explains most of its step,** 10.5 of 14.0 % (−16.9 … −11.0). The rest may come from score_baselibs, which has also
  changed the code of the offset pointers between these two releases. That was not measured.
- **In one process that sleeps** #218 and #268 save about 4 % each. In two processes that sleep the wake-up varies more than that.

## 2026-12-31, 6 × Arm Neoverse N2: communication 0.1.1 to 0.8.0

| | |
|---|---|
| Releases | 0.1.1 (S-CORE v0.5.0-alpha) with score_baselibs 0.1.3; 0.1.2 (S-CORE v0.5.0-beta) with score_baselibs 0.2.2; 0.1.4 with score_baselibs 0.2.4; 0.2.0 with score_baselibs 0.2.6; 0.2.1 (S-CORE v0.7.0) with score_baselibs 0.2.7; 0.3.0 (S-CORE v0.8.0) with score_baselibs 0.2.9; 0.4.0 (S-CORE v0.9.0) with score_baselibs 0.2.12; 0.5.0 with score_baselibs 0.2.14; 0.6.0 (S-CORE v0.10.0) with score_baselibs 0.2.17; 0.7.0 (S-CORE v1.0.0) with score_baselibs 0.3.0; 0.8.0 with score_baselibs 0.3.0 |
| Benchmark | commit `dda73bc` |
| Machines | 6 of GitHub's ARM64 machines: 4 CPUs, Arm Neoverse N2 |
| Kernel | 7.0.0-1020-azure, isolated CPUs: none |
| Compiler | GCC 13.3.0, `-c opt` |
| Scheduler | one process, sleeping: SCHED_FIFO 99; two processes, sleeping: SCHED_FIFO 99; two processes, polling: SCHED_OTHER |
| Method | `tools/measure.sh`: 12 rounds, at least 23,857 round trips for every value |
| Run | [measure, 52994220569](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/52994220569) |
| Raw data | [machine 1](../site/data/raw/2026-12-31-2/machine-1), [machine 2](../site/data/raw/2026-12-31-2/machine-2), [machine 3](../site/data/raw/2026-12-31-2/machine-3), [machine 4](../site/data/raw/2026-12-31-2/machine-4), [machine 5](../site/data/raw/2026-12-31-2/machine-5), [machine 6](../site/data/raw/2026-12-31-2/machine-6) |

All 11 releases of this run, against 0.1.1:

| Release | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 0.1.2 (S-CORE v0.5.0-beta) | ≈ −0.4 % (−1.7 … +1.0) | −1.9 % (−3.5 … −0.4) | −14.0 % (−16.9 … −11.0) |
| 0.1.4 | ≈ +0.6 % (−0.7 … +1.9) | ≈ −0.5 % (−2.7 … +1.6) | −13.1 % (−16.2 … −9.9) |
| 0.2.0 | −2.1 % (−3.2 … −1.0) | −4.2 % (−5.6 … −2.7) | −37.9 % (−39.8 … −35.9) |
| 0.2.1 (S-CORE v0.7.0) | −1.5 % (−2.5 … −0.5) | −4.7 % (−6.4 … −2.9) | −37.6 % (−38.7 … −36.4) |
| 0.3.0 (S-CORE v0.8.0) | −5.3 % (−6.8 … −3.8) | −5.7 % (−7.3 … −4.2) | −48.6 % (−49.9 … −47.2) |
| 0.4.0 (S-CORE v0.9.0) | −5.5 % (−6.8 … −4.2) | −5.6 % (−7.2 … −4.1) | −50.6 % (−51.7 … −49.5) |
| 0.5.0 | −4.9 % (−6.4 … −3.5) | −6.5 % (−7.9 … −5.1) | −51.1 % (−52.1 … −50.0) |
| 0.6.0 (S-CORE v0.10.0) | −6.1 % (−7.6 … −4.5) | −5.1 % (−7.1 … −3.1) | −51.5 % (−52.7 … −50.4) |
| 0.7.0 (S-CORE v1.0.0) | −7.5 % (−9.0 … −6.0) | −6.5 % (−7.7 … −5.3) | −53.9 % (−55.0 … −52.8) |
| 0.8.0 | −7.9 % (−9.4 … −6.4) | −6.7 % (−7.6 … −5.8) | −52.8 % (−54.3 … −51.3) |

What each release has changed, against the one before it:

| Release | One process, sleeping | Two processes, sleeping | Two processes, polling |
|---|---|---|---|
| 0.1.2 (S-CORE v0.5.0-beta) | ≈ −0.4 % (−1.7 … +1.0) | −1.9 % (−3.5 … −0.4) | −14.0 % (−16.9 … −11.0) |
| 0.1.4 | +1.0 % (+0.8 … +1.2) | ≈ +1.4 % (−0.3 … +3.2) | +1.0 % (+0.1 … +2.0) |
| 0.2.0 | −2.7 % (−2.9 … −2.4) | −3.6 % (−5.3 … −1.9) | −28.5 % (−30.5 … −26.5) |
| 0.2.1 (S-CORE v0.7.0) | +0.6 % (+0.4 … +0.8) | ≈ −0.5 % (−1.4 … +0.3) | ≈ +0.5 % (−2.4 … +3.5) |
| 0.3.0 (S-CORE v0.8.0) | −3.9 % (−4.6 … −3.1) | ≈ −1.1 % (−2.3 … +0.1) | −17.6 % (−19.0 … −16.1) |
| 0.4.0 (S-CORE v0.9.0) | ≈ −0.2 % (−0.7 … +0.2) | ≈ +0.1 % (−1.3 … +1.5) | −4.0 % (−5.8 … −2.1) |
| 0.5.0 | +0.6 % (0.0 … +1.2) | ≈ −0.9 % (−2.0 … +0.2) | −0.9 % (−1.8 … 0.0) |
| 0.6.0 (S-CORE v0.10.0) | −1.2 % (−1.6 … −0.8) | +1.4 % (+0.2 … +2.7) | −1.0 % (−1.9 … −0.1) |
| 0.7.0 (S-CORE v1.0.0) | −1.6 % (−1.8 … −1.4) | −1.4 % (−2.8 … −0.1) | −4.8 % (−5.9 … −3.8) |
| 0.8.0 | −0.4 % (−0.6 … −0.1) | ≈ −0.2 % (−1.6 … +1.2) | +2.3 % (+0.5 … +4.2) |

What the newest release has changed, all machines together:

| Round trip | 0.8.0 against 0.7.0 | in words |
|---|---|---|
| One process, sleeping | −0.4 % (−0.6 … −0.1) | 0.4 % faster |
| Two processes, sleeping | ≈ −0.2 % (−1.6 … +1.2) | no difference shown |
| Two processes, polling | +2.3 % (+0.5 … +4.2) | 2.3 % slower |

The median of the times of all machines, and the range of their changes:

| Round trip | 0.1.1 | 0.7.0 | 0.8.0 | 0.8.0 against 0.1.1 | without mw::com |
|---|---|---|---|---|---|
| One process, sleeping | 18.6 µs | 17.2 µs | 17.1 µs | −9.9 … −5.7 % | 14.3 µs |
| Two processes, sleeping | 23.6 µs | 22.6 µs | 22.3 µs | −7.9 … −5.3 % | 18.8 µs |
| Two processes, polling | 2.29 µs | 1.08 µs | 1.10 µs | −54.5 … −50.7 % | 0.30 µs |

Each machine on its own, with the change against 0.1.1 and its 95 % confidence interval. In the last
row every machine counts as one observation.

**One process, sleeping**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 18.35 µs | 16.94 µs, −7.8 % (−8.7 … −6.9) | 16.89 µs, −8.2 % (−8.9 … −7.4) |
| 2 | 19.04 µs | 17.20 µs, −9.5 % (−10.0 … −8.9) | 17.15 µs, −9.9 % (−10.2 … −9.5) |
| 3 | 17.51 µs | 16.32 µs, −7.0 % (−7.8 … −6.2) | 16.30 µs, −7.0 % (−7.9 … −6.1) |
| 4 | 18.58 µs | 17.60 µs, −5.2 % (−6.0 … −4.5) | 17.56 µs, −5.7 % (−6.6 … −4.7) |
| 5 | 18.63 µs | 17.28 µs, −7.4 % (−8.2 … −6.5) | 17.14 µs, −8.1 % (−8.9 … −7.2) |
| 6 | 19.55 µs | 17.83 µs, −8.3 % (−9.3 … −7.4) | 17.80 µs, −8.6 % (−9.3 … −7.8) |
| all | 18.61 µs | 17.24 µs, −7.5 % (−9.0 … −6.0) | 17.14 µs, −7.9 % (−9.4 … −6.4) |

**Two processes, sleeping**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 23.25 µs | 21.68 µs, −7.0 % (−7.5 … −6.4) | 21.77 µs, −6.4 % (−7.0 … −5.9) |
| 2 | 23.81 µs | 23.02 µs, −6.8 % (−11.2 … −2.0) | 22.25 µs, −7.9 % (−11.3 … −4.3) |
| 3 | 22.40 µs | 20.96 µs, −6.3 % (−7.7 … −4.9) | 21.03 µs, −6.4 % (−7.6 … −5.3) |
| 4 | 23.48 µs | 22.12 µs, −6.3 % (−8.8 … −3.7) | 22.36 µs, −5.3 % (−7.9 … −2.6) |
| 5 | 25.28 µs | 22.98 µs, −8.0 % (−11.6 … −4.3) | 23.38 µs, −7.3 % (−10.8 … −3.7) |
| 6 | 24.13 µs | 23.66 µs, −4.6 % (−8.0 … −1.1) | 22.71 µs, −6.8 % (−8.4 … −5.3) |
| all | 23.64 µs | 22.55 µs, −6.5 % (−7.7 … −5.3) | 22.31 µs, −6.7 % (−7.6 … −5.8) |

**Two processes, polling**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 2.25 µs | 1.03 µs, −54.4 % (−55.8 … −52.8) | 1.11 µs, −52.3 % (−54.8 … −49.6) |
| 2 | 2.40 µs | 1.07 µs, −55.3 % (−56.5 … −54.1) | 1.10 µs, −54.1 % (−55.1 … −53.1) |
| 3 | 2.19 µs | 1.03 µs, −54.5 % (−56.8 … −52.1) | 0.99 µs, −54.5 % (−56.5 … −52.5) |
| 4 | 2.34 µs | 1.10 µs, −52.9 % (−56.0 … −49.7) | 1.10 µs, −51.8 % (−54.3 … −49.3) |
| 5 | 2.20 µs | 1.10 µs, −52.5 % (−54.7 … −50.2) | 1.11 µs, −50.7 % (−52.8 … −48.6) |
| 6 | 2.40 µs | 1.12 µs, −53.6 % (−54.1 … −53.1) | 1.12 µs, −53.2 % (−54.0 … −52.5) |
| all | 2.29 µs | 1.08 µs, −53.9 % (−55.0 … −52.8) | 1.10 µs, −52.8 % (−54.3 … −51.3) |

### Observations

- **Polling got faster in three steps:** by 14.0 % with 0.1.2, by 28.5 % with 0.2.0 and by 17.6 % with 0.3.0. No other step is
  larger than 5 %. The entry above shows the three changes behind them.
- **0.8.0 does not seem to be slower than 0.7.0.** Here it needs 2.3 % more when polling (+0.5 … +4.2). But the run before showed no
  difference, and all 11 machines of both runs together do not either: ≈ +1.3 % (−0.3 … +3.0). With 30 steps in the table, one or
  two can be expected to show a difference that is not there.
- **This run confirms the one before.** Here 0.7.0 needs 7.5, 6.5 and 53.9 % less time than 0.1.1, in the order of the tables. In
  the run before, on other machines, it was 7.1, 6.9 and 53.9 %.

## 2026-12-31, 5 × Arm Neoverse N2: communication 0.8.0

| | |
|---|---|
| Releases | 0.1.1 (S-CORE v0.5.0-alpha) with score_baselibs 0.1.3; 0.7.0 (S-CORE v1.0.0) with score_baselibs 0.3.0; 0.8.0 with score_baselibs 0.3.0 |
| Benchmark | commit `3aa4762` |
| Machines | 5 of GitHub's ARM64 machines: 4 CPUs, Arm Neoverse N2 |
| Kernel | 7.0.0-1020-azure, isolated CPUs: none |
| Compiler | GCC 13.3.0, `-c opt` |
| Scheduler | one process, sleeping: SCHED_FIFO 99; two processes, sleeping: SCHED_FIFO 99; two processes, polling: SCHED_OTHER |
| Method | `tools/measure.sh`: 12 rounds, at least 22,243 round trips for every value |
| Run | [measure, 52945712925](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/52945712925) |
| Raw data | [machine 1](../site/data/raw/2026-12-31/machine-1), [machine 2](../site/data/raw/2026-12-31/machine-2), [machine 3](../site/data/raw/2026-12-31/machine-3), [machine 4](../site/data/raw/2026-12-31/machine-4), [machine 5](../site/data/raw/2026-12-31/machine-5) |

What the newest release has changed, all machines together:

| Round trip | 0.8.0 against 0.7.0 | in words |
|---|---|---|
| One process, sleeping | −0.7 % (−1.1 … −0.3) | 0.7 % faster |
| Two processes, sleeping | ≈ 0.0 % (−0.8 … +0.7) | no difference shown |
| Two processes, polling | ≈ +0.2 % (−3.3 … +3.8) | no difference shown |

The median of the times of all machines, and the range of their changes:

| Round trip | 0.1.1 | 0.7.0 | 0.8.0 | 0.8.0 against 0.1.1 | without mw::com |
|---|---|---|---|---|---|
| One process, sleeping | 18.1 µs | 16.8 µs | 16.6 µs | −9.8 … −6.4 % | 13.7 µs |
| Two processes, sleeping | 24.6 µs | 22.3 µs | 22.6 µs | −9.8 … −4.6 % | 18.1 µs |
| Two processes, polling | 2.30 µs | 1.05 µs | 1.06 µs | −55.7 … −52.6 % | 0.34 µs |

Each machine on its own, with the change against 0.1.1 and its 95 % confidence interval. In the last
row every machine counts as one observation.

**One process, sleeping**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 17.12 µs | 16.05 µs, −6.3 % (−6.8 … −5.8) | 15.96 µs, −6.8 % (−7.2 … −6.5) |
| 2 | 19.27 µs | 17.51 µs, −9.0 % (−9.7 … −8.3) | 17.35 µs, −9.8 % (−10.3 … −9.3) |
| 3 | 17.78 µs | 16.70 µs, −6.2 % (−6.7 … −5.6) | 16.55 µs, −6.9 % (−7.6 … −6.3) |
| 4 | 18.23 µs | 16.79 µs, −7.8 % (−8.6 … −7.0) | 16.62 µs, −8.7 % (−9.5 … −7.9) |
| 5 | 18.05 µs | 16.94 µs, −6.2 % (−6.7 … −5.6) | 16.92 µs, −6.4 % (−6.9 … −5.9) |
| all | 18.05 µs | 16.79 µs, −7.1 % (−8.7 … −5.5) | 16.62 µs, −7.7 % (−9.5 … −5.9) |

**Two processes, sleeping**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 21.97 µs | 20.64 µs, −6.3 % (−7.2 … −5.3) | 20.67 µs, −6.2 % (−7.1 … −5.4) |
| 2 | 28.14 µs | 25.52 µs, −9.3 % (−12.6 … −5.9) | 25.39 µs, −9.8 % (−13.0 … −6.3) |
| 3 | 24.63 µs | 22.25 µs, −7.8 % (−10.6 … −4.9) | 21.80 µs, −8.3 % (−11.7 … −4.7) |
| 4 | 23.26 µs | 22.25 µs, ≈ −4.3 % (−8.6 … +0.1) | 22.64 µs, −4.6 % (−8.6 … −0.3) |
| 5 | 25.72 µs | 24.09 µs, −6.5 % (−10.3 … −2.5) | 24.25 µs, −5.6 % (−9.6 … −1.3) |
| all | 24.63 µs | 22.25 µs, −6.9 % (−9.1 … −4.5) | 22.64 µs, −6.9 % (−9.5 … −4.2) |

**Two processes, polling**

| Machine | 0.1.1 | 0.7.0 | 0.8.0 |
|---|---|---|---|
| 1 | 2.21 µs | 1.00 µs, −55.3 % (−57.1 … −53.4) | 1.03 µs, −54.1 % (−56.2 … −51.8) |
| 2 | 2.37 µs | 1.10 µs, −52.5 % (−54.3 … −50.6) | 1.07 µs, −53.3 % (−55.3 … −51.3) |
| 3 | 2.37 µs | 1.06 µs, −54.1 % (−56.0 … −52.1) | 1.03 µs, −55.7 % (−56.6 … −54.7) |
| 4 | 2.24 µs | 1.04 µs, −54.0 % (−55.8 … −52.2) | 1.06 µs, −52.6 % (−55.0 … −50.0) |
| 5 | 2.30 µs | 1.05 µs, −53.7 % (−55.7 … −51.6) | 1.06 µs, −53.5 % (−56.0 … −50.9) |
| all | 2.30 µs | 1.05 µs, −53.9 % (−55.1 … −52.7) | 1.06 µs, −53.8 % (−55.3 … −52.4) |

### Observations

- **0.8.0 is as fast as 0.7.0.** The only difference is 0.1 µs in one process that sleeps. It is tiny, but four of the five
  machines show it on their own.
- **This run confirms the one before.** Here 0.7.0 needs 7.1, 6.9 and 53.9 % less time than 0.1.1, in the order of the tables.
  On 30 December, on other machines, it was 8.3, 7.3 and 54.4 %.

## 2026-12-30, 6 × Arm Neoverse N2: S-CORE v1.0.0, v0.10.0 and v0.5.0-alpha

The [results page](https://intilinux-eng.github.io/scrample-pingpong-bench/) shows this run with charts and explains it.

| | |
|---|---|
| Releases | v0.5.0-alpha: `score_communication` 0.1.1, `score_baselibs` 0.1.3; v0.10.0: 0.6.0 and 0.2.17; v1.0.0: 0.7.0 and 0.3.0 |
| Commit | `0535d6d` |
| Machines | 6 of GitHub's ARM64 machines: 4 CPUs, Arm Neoverse N2 |
| Kernel | 7.0.0-1020-azure, isolated CPUs: none |
| Compiler | GCC 13.3.0, `-c opt` |
| Scheduler | one process, sleeping: SCHED_FIFO 99; two processes, sleeping: SCHED_FIFO 99; two processes, polling: SCHED_OTHER |
| Method | `tools/measure.sh`: 12 rounds, at least 23,172 round trips for every value |
| Run | [measure, 52741131438](https://github.com/intilinux-eng/scrample-pingpong-bench/actions/runs/52741131438) |
| Raw data | [machine 1](../site/data/raw/2026-12-30/machine-1), [machine 2](../site/data/raw/2026-12-30/machine-2), [machine 3](../site/data/raw/2026-12-30/machine-3), [machine 4](../site/data/raw/2026-12-30/machine-4), [machine 5](../site/data/raw/2026-12-30/machine-5), [machine 6](../site/data/raw/2026-12-30/machine-6) |

All machines together: the median of their times, and the range of their changes.

| Round trip | v0.5.0-alpha | v0.10.0 | v1.0.0 | change to v1.0.0 | without mw::com |
|---|---|---|---|---|---|
| One process, sleeping | 18.4 µs | 17.2 µs | 16.8 µs | −11.1 … −5.7 % | 14.0 µs |
| Two processes, sleeping | 24.7 µs | 23.2 µs | 23.5 µs | −11.9 … −2.6 % | 18.7 µs |
| Two processes, polling | 2.29 µs | 1.10 µs | 1.04 µs | −56.1 … −53.5 % | 0.31 µs |

Each machine on its own, with the change against v0.5.0-alpha and its 95 % confidence interval. In the last
row every machine counts as one observation.

**One process, sleeping**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1 | 18.66 µs | 17.80 µs, −4.6 % (−5.3 … −3.9) | 17.44 µs, −6.4 % (−7.4 … −5.3) |
| 2 | 17.80 µs | 17.11 µs, −4.0 % (−4.6 … −3.4) | 16.83 µs, −5.7 % (−6.2 … −5.1) |
| 3 | 18.80 µs | 17.20 µs, −7.6 % (−9.0 … −6.2) | 16.84 µs, −9.6 % (−10.7 … −8.5) |
| 4 | 18.21 µs | 16.79 µs, −7.7 % (−8.3 … −7.0) | 16.52 µs, −9.1 % (−9.8 … −8.5) |
| 5 | 19.30 µs | 17.48 µs, −9.3 % (−9.7 … −8.9) | 17.15 µs, −11.1 % (−11.7 … −10.5) |
| 6 | 17.81 µs | 16.83 µs, −5.5 % (−6.2 … −4.8) | 16.42 µs, −8.0 % (−8.7 … −7.3) |
| all | 18.43 µs | 17.16 µs, −6.5 % (−8.6 … −4.3) | 16.84 µs, −8.3 % (−10.4 … −6.2) |

**Two processes, sleeping**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1 | 25.44 µs | 22.57 µs, −9.9 % (−12.9 … −6.8) | 23.44 µs, −8.6 % (−13.4 … −3.6) |
| 2 | 23.59 µs | 21.87 µs, −6.8 % (−9.3 … −4.3) | 21.54 µs, −7.5 % (−10.1 … −4.7) |
| 3 | 23.68 µs | 22.22 µs, −7.0 % (−11.0 … −2.8) | 22.52 µs, −5.9 % (−10.4 … −1.2) |
| 4 | 27.43 µs | 25.02 µs, −9.2 % (−13.9 … −4.1) | 24.30 µs, −11.9 % (−15.8 … −7.8) |
| 5 | 24.03 µs | 23.80 µs, ≈ −2.1 % (−4.8 … +0.6) | 23.60 µs, ≈ −2.6 % (−6.1 … +1.0) |
| 6 | 25.59 µs | 23.97 µs, −6.4 % (−9.3 … −3.3) | 23.64 µs, −6.9 % (−10.0 … −3.7) |
| all | 24.73 µs | 23.19 µs, −6.9 % (−9.7 … −4.1) | 23.52 µs, −7.3 % (−10.4 … −4.0) |

**Two processes, polling**

| Machine | v0.5.0-alpha | v0.10.0 | v1.0.0 |
|---|---|---|---|
| 1 | 2.30 µs | 1.15 µs, −50.3 % (−53.2 … −47.2) | 1.09 µs, −53.5 % (−56.2 … −50.6) |
| 2 | 2.38 µs | 1.11 µs, −51.4 % (−53.2 … −49.5) | 1.04 µs, −54.7 % (−56.3 … −53.1) |
| 3 | 2.24 µs | 1.08 µs, −51.5 % (−53.3 … −49.7) | 1.03 µs, −54.4 % (−55.9 … −52.8) |
| 4 | 2.26 µs | 1.10 µs, −51.4 % (−52.7 … −50.0) | 1.05 µs, −53.6 % (−54.9 … −52.3) |
| 5 | 2.41 µs | 1.16 µs, −51.5 % (−52.9 … −50.2) | 1.05 µs, −56.1 % (−58.4 … −53.8) |
| 6 | 2.29 µs | 1.09 µs, −52.7 % (−55.5 … −49.6) | 1.03 µs, −54.0 % (−55.9 … −52.1) |
| all | 2.29 µs | 1.10 µs, −51.5 % (−52.3 … −50.7) | 1.04 µs, −54.4 % (−55.4 … −53.4) |

### Observations

- **Zero-copy holds.** Between 64 B and 10 MiB the median of v1.0.0 changes by less than 1 % for all machines together, and by
  1.8 % at most on a single one.
- **1.2 to 1.6 µs saved, however the programs wait.** With all machines together, that is how much shorter a round trip got
  from v0.5.0-alpha to v1.0.0. When polling, it is more than half of the time. When sleeping, it is a small part, because the
  wake-up takes so long. This fits the explanation in [05](05-lola-internals.md#receiving): the data path got faster, the
  wake-up did not.
- **Most of it came with v0.10.0.** Compared directly, with all machines together, v1.0.0 is 6.0 % faster than v0.10.0 when
  polling (−8.3 … −3.7) and 2.0 % in one process that sleeps (−2.4 … −1.6). In two processes that sleep no difference was
  shown (≈ −0.4 %, −2.0 … +1.4).
- **What mw::com adds** to the same exchange without it: 2.5 to 3.4 µs in one process, 3.6 to 5.6 µs in two, 0.7 to 0.8 µs
  when polling.
- **A futex would be quicker than a socket.** LoLa wakes up other processes through a Unix domain socket. The same wake-up
  through a futex takes 4.1 to 5.9 µs less for a round trip. That is more than three times what all releases since
  v0.5.0-alpha have saved.
- **Copying is what costs time.** If the Master writes all bytes and the Reflector copies them back, 10 MiB take about 630 µs
  instead of 23.
- **Two processes that sleep scatter the most.** With v1.0.0 the machines need 21.5 to 24.3 µs, and the change since
  v0.5.0-alpha goes from −12 to −3 %. On machine 5 alone no difference would have been shown. That is why one machine is not
  enough.
