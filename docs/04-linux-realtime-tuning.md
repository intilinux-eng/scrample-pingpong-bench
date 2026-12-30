# 04 Linux real-time tuning for latency measurements

A latency benchmark measures the whole machine. Without preparation, the tail of the distribution
shows the scheduler, interrupts and frequency scaling, not the code under test. This is the
complete checklist, with a way to verify each item.

## What the published runs use

The [published results](results-log.md) come from GitHub's ARM64 machines. These are virtual machines, so only the
second half of the checklist is possible there:

- **Yes:** pinning, `SCHED_FIFO`, locked memory (items 6 to 8). `run_benchmark.sh` does all three by itself. Only polling
  runs under the normal scheduler, [below](#polling-and-sched_fifo) is why.
- **No:** isolated cores, no timer tick, no interrupts, a fixed frequency (items 1 to 5). They need control over the boot
  and over the physical computer, which other users share.

That is enough for the typical round trip and for comparing releases, because the releases take turns on the same machine.
It is not enough for the slowest round trips: they show what else the computer had to do. Whoever needs a worst case has
to go through the whole list on hardware of their own.

## Checklist

| # | Setting | Why | Verify |
|---|---|---|---|
| 1 | Isolate the benchmark cores | keeps other tasks off them | `cat /sys/devices/system/cpu/isolated` |
| 2 | Stop the timer tick on them | removes the periodic tick interrupt | `cat /sys/devices/system/cpu/nohz_full` |
| 3 | Move RCU callbacks away | removes kernel housekeeping | kernel command line |
| 4 | Keep device interrupts away | an IRQ preempts even `SCHED_FIFO` 99 | `/proc/interrupts` |
| 5 | `performance` governor | no frequency ramp-up inside a sample | `cpupower frequency-info` |
| 6 | Pin the process | no migration, warm caches | `taskset -cp <pid>` |
| 7 | `SCHED_FIFO` | not preempted by normal tasks | `chrt -p <pid>` |
| 8 | Lock memory | no page faults mid-measurement | `grep VmLck /proc/<pid>/status` |

## Boot parameters (items 1 to 4)

For cores 2 and 3, add to the kernel command line (`GRUB_CMDLINE_LINUX` in `/etc/default/grub`,
then `sudo update-grub` and reboot):

```text
isolcpus=2,3 nohz_full=2,3 rcu_nocbs=2,3 irqaffinity=0-1
```

- `isolcpus` removes the cores from the general scheduler. Only tasks pinned there run there.
- `nohz_full` stops the scheduler tick on a core while it runs a single task.
- `rcu_nocbs` moves RCU callback processing to other cores.
- `irqaffinity` sets the default CPU set for device interrupts.

Pick two physical cores. If hyper-threading is on, the sibling of an isolated core shares its
execution resources; isolate the sibling too or disable SMT. `lscpu -e` shows which CPUs share a core.

## Frequency scaling (item 5)

```bash
sudo cpupower frequency-set -g performance
```

`run_benchmark.sh` warns when a benchmark core uses another governor.

## Pinning and scheduling (items 6 and 7)

```bash
sudo prlimit --pid $$ --rtprio=99 --memlock=unlimited    # once per shell
taskset -c 2,3 chrt -f 99 ./score_pingpong_bench ...
```

- `prlimit` raises the limits of the shell, and the programs started from it inherit them. That is all a
  normal user needs for `SCHED_FIFO` and for locking memory (item 8). `run_benchmark.sh` does it for itself.
  The alternative, `sudo chrt ...`, runs the whole benchmark as root. It then leaves files in `/dev/shm`
  that a later run without root cannot replace.
- `taskset -c` sets the CPU affinity. Threads the process creates later inherit it.
- `chrt -f 99` selects `SCHED_FIFO` at the highest priority. Threads inherit the policy, including the
  middleware's own threads.

With two processes the script pins the Master and the Reflector to one core each. With one process it gives
both cores to that process, and the scheduler places the threads. Where they really ran is in the
results: `cpus 2 > 3 > 2` means sender, Reflector, receiver.

### Isolated cores and threads of one process

`isolcpus` takes the cores out of the scheduler's load balancing. That is the point of it, but it has a side
effect on a program with several threads:

| Scheduler | Cores | What the threads do | Seen in the test |
|---|---|---|---|
| `SCHED_OTHER` | normal | are spread by the load balancer | `cpus 0,1 > 0,1 > 0,1` |
| `SCHED_OTHER` | isolated | **all stay on the core on which the program was started** | `cpus 2 > 2 > 2` |
| `SCHED_FIFO` | isolated | a thread that wakes up while its core is busy moves to the other one | `cpus 2,3 > 2,3 > 2,3` |

In the second case the benchmark no longer sends anything from core to core. With polling it is a disaster,
because two threads that never sleep share one core: a round trip takes milliseconds instead of microseconds.

The test was the benchmark itself in an emulated machine with four CPUs, kernel 6.8 and `isolcpus=2,3`, because GitHub's
machines have no isolated cores. The kernel source agrees: isolated CPUs have no scheduling domain, and
`select_task_rq_fair()` looks for a better CPU only inside the domains of the current one, while the real-time scheduler
(`find_lowest_rq()`) does not need them.

So on isolated cores:

- one process that sleeps between messages: use `SCHED_FIFO` (the default of `run_benchmark.sh`, which warns
  about the other case);
- one process that polls: pin each thread (`--cores`, the script does it);
- two processes with one core each: nothing to do.

### Polling and SCHED_FIFO

A FIFO task that never blocks starves everything else on its core, including kernel threads that have work
to do there. A benchmark that sleeps between messages is safe. One that polls is not, and the kernel defends itself:

- Up to Linux 6.11 real-time tasks are throttled to 95 % of each second
  (`/proc/sys/kernel/sched_rt_runtime_us` = 950000). A task that spins is paused for 50 ms per second.
- Since Linux 6.12 the "fair server" does that job. Normal tasks that are starved on a CPU get up to 50 ms
  per second there, and a spinning real-time task waits meanwhile. If there are none, nothing happens.

Either way a pause of up to 50 ms can land in the results. `run_benchmark.sh` therefore runs polling
under the normal scheduler. On an isolated core nothing competes with it anyway.

## Memory (item 8)

The benchmark calls `mlockall(MCL_CURRENT | MCL_FUTURE)` when the limit for locked memory is off, or when
started as root. That maps and pins every page up front, including the shared-memory slots, so the first
access to a 10 MiB payload does not fault. The shared memory lives in `/dev/shm`; it needs about 100 MiB
there, and Docker's default of 64 MiB is too small (`--shm-size`, already set in the dev container).

## The kernel itself

A standard kernel can delay even a `SCHED_FIFO` task while it runs non-preemptible kernel code. A
`PREEMPT_RT` kernel bounds that delay. `uname -v` shows `PREEMPT_RT` when it is active.

Before trusting any result, measure the machine without the middleware:

```bash
sudo cyclictest --mlockall --priority=99 --affinity=2,3 --threads=2 --interval=200 --duration=60
```

`cyclictest` (package `rt-tests`) reports the wake-up latency of the system. If its maximum is
100 µs, no benchmark on that machine can show a meaningful p99.9 below that.
