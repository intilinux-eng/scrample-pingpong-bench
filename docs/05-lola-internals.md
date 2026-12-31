# 05 LoLa internals: how the zero-copy path works

How the shared-memory binding of `score::mw::com` (LoLa) moves a sample, and what that means for the
numbers this benchmark measures. Checked against the source and the design documents of
`score_communication` 0.7.0. File names below are relative to
[`score/mw/com/impl/bindings/lola/`](https://github.com/eclipse-score/communication/tree/v0.7.0/score/mw/com/impl/bindings/lola)
unless they say otherwise. Re-check after a version bump.

## What a service instance puts in /dev/shm

`OfferService()` creates the shared-memory objects of a service instance (`shm_path_builder.cpp`):

| Object | Name | Who writes it |
|---|---|---|
| Data | `lola-data-<service id>-<instance id>` | the skeleton only; proxies map it read-only |
| Control (QM) | `lola-ctl-<service id>-<instance id>` | the skeleton and every proxy |
| Control (ASIL-B) | the same name plus `-b` | the skeleton and the ASIL-B proxies, only for ASIL-B instances |
| Methods | `lola-methods-…` | only for services with methods |

The ids are zero-padded. The benchmark's Topic_A (service id 6433, instance 1) shows up as
`/dev/shm/lola-data-0000000000006433-00001` and `/dev/shm/lola-ctl-0000000000006433-00001`.

The data object holds, for every event, a vector of sample slots of the event's type
(`EventDataStorage<SampleType>`). There are exactly `numberOfSampleSlots` of them, as the manifest
says, allocated once when the service is offered. In the benchmark that is 5 slots of about 10 MiB per
topic.

The control object holds, for every event, an `EventControl`: one status word per slot
(`EventDataControl`), the subscription state (`EventSubscriptionControl`) and the transaction logs used
for crash recovery (`TransactionLogSet`).

Data and control are separate objects because they need different access rights. Everyone has to
write the control part, but only the provider may write the data.

## One 64-bit word per slot

Each slot has an `EventSlotStatus` (`event_slot_status.h`), kept in a `std::atomic<std::uint64_t>`:

- the upper 32 bits are a timestamp, really a counter that grows with every `Send()`;
- the lower 32 bits are a reference count: how many proxies are holding the slot right now.

Two values are markers, not timestamps: 0 means "never written", and another one means "being
written". Timestamp and count share one word on purpose: they have to change together. The design
requires that atomic to be lock-free, which a 64-bit word is on 64-bit platforms.

## Sending

1. `Allocate()` scans the status words for a slot that is empty, or has a reference count of 0 and the
   oldest timestamp. It claims the slot with `compare_exchange`, marking it "being written". If the
   word changed in the meantime, the scan starts over.
2. The application writes the sample straight into the slot, through the `SampleAllocateePtr`.
3. `Send()` writes a new timestamp into the slot. From that moment proxies can see the sample. Then the
   skeleton sends a notification (see below).

## Receiving

`GetNewSamples()` scans for slots with a timestamp newer than the last one this proxy has seen,
increments their reference count with `compare_exchange`, and hands out a `SamplePtr` for each one.
When a `SamplePtr` is destroyed, the count goes down again.

So the whole data path is `load`, `store` and `compare_exchange` on a handful of atomics: no lock and
no system call. The slots are not kept sorted on purpose, because sorting could not be done lock-free.
The design expects fewer than 50 slots, so a scan touches only a few cache lines
(`dependability/event_data_control/event_data_control_unit_design.md`).

Structures in shared memory are reached through offset pointers (next section), which cost a little
arithmetic on every access. To keep that off the hot path, skeletons and proxies resolve them once,
when the service is offered or the proxy is created, into "local views" with ordinary pointers.

It was not always like that. Polling got more than twice as fast from 0.1.1 to 0.8.0, and three changes made most of the
difference. Each of them saves work with offset pointers:

| Change | In release | What it does | Round trip with polling |
|---|---|---|---|
| [7c2fbec6](https://github.com/eclipse-score/communication/commit/7c2fbec6db780ffb08d19849a7f5250f479e2b0e) | 0.1.2 | For every mark in the transaction log ([below](#built-to-survive-crashes)) the same entry was looked up three times. Now it is once | −10.5 % (−13.3 … −7.7) |
| [#218](https://github.com/eclipse-score/communication/pull/218) | 0.2.0 | Local views for the status words of the slots | −27.5 % (−29.8 … −25.2) |
| [#268](https://github.com/eclipse-score/communication/pull/268) | 0.3.0 | Local views for the transaction log | −19.2 % (−20.9 … −17.4) |

These numbers are not taken from the releases, which have hundreds of other changes. The code right before and right after
each of the three was measured on its own ([how](06-comparing-releases.md#down-to-a-single-change),
[results](results-log.md)).

A `perf` profile of the benchmark with polling, which leaves only the data path, shows the same from another side:

| `score_communication` | S-CORE | Time in offset-pointer functions | Time in local-view classes |
|---|---|---|---|
| 0.1.1 | v0.5.0-alpha | 47 % | – |
| 0.6.0 | v0.10.0 | 2 % | 38 % |
| 0.7.0 | v1.0.0 | 0 % | 42 % |

(The profile was taken on x86-64. It shows shares, not times.) In microseconds, programs that sleep have gained about as much as
programs that poll. So the data path got faster, and the wake-up did not.
[06](06-comparing-releases.md#finding-out-where-a-difference-comes-from) compares the configurations.

### It is not a queue

The provider reuses the oldest slot that nobody holds. A proxy that reads too slowly loses samples; it
does not slow the provider down. `Subscribe(max_samples)` says how many samples a proxy may hold at
once. The design document's sizing rule is `numberOfSampleSlots = 1 + the sum of max_samples over all
subscribers`, and the integrator has to do that sum: LoLa allocates exactly what the manifest says.

The benchmark has one subscriber per topic with `Subscribe(2)` and 5 slots, so it has room to spare.
It also never loses a sample, because only one message is in flight at a time.

## Notifications take a side channel

The receive handler is not triggered through shared memory. The design weighs a mutex and condition
variable in shared memory (a `futex` call on both sides, and hard to scale to many events) against a
message channel of the operating system, and picks the channel
(`dependability/lola_binding_component_design.md`):

| Linux | QNX |
|---|---|
| Unix domain sockets (`score/message_passing/unix_domain`) | QNX dispatch (`score/message_passing/qnx_dispatch`) |

This has not changed from 0.1.1 to 0.7.0. (0.1.1 also opens a POSIX message queue per process, which is easy to
mistake for the notification channel. In a system-call trace all notifications went through `sendmsg()`, and the only
message on the queue was the one that stops the reader at shutdown.)

One notification between two processes costs these system calls, as seen with `strace`:

1. The sender calls `sendmsg()` once: 1 byte type, 2 bytes size, 9 bytes that name the event. It does so
   inside `Send()`, on the application's thread, for one process after the other in the order of their
   process ids.
2. In each receiving process a single thread wakes up from `poll()`, calls `recvmsg()` twice (header,
   body) and then runs the receive handlers itself.

Each process sends all its LoLa messages over one channel (two with ASIL-B), and duplicates are merged: if
two proxies in one process wait for the same event, the provider is asked to notify that process only
once. A process can have at most five receive handlers for one event (`kMaxReceiveHandlersPerEvent`). The
rest is not called, only an error is logged.

Inside a single process there is no IPC at all. `Send()` puts a task into the queue of mw::com's pool of two
worker threads, and one of them calls the handlers in the order in which they were registered. Since 0.6.0
`Send()` skips all of this if nobody has registered a handler, for example because every subscriber polls.

This is what the benchmark really measures. With the payload out of the picture, a round trip of
`BM_PingPong_NoFill` is a few atomic operations and one or two thread wake-ups: two between processes, but
only one inside a process ([03](03-benchmark-design.md), section 14).

## A different address in every process

Each process maps the shared memory at its own address, so nothing inside it can hold a normal
pointer. LoLa uses `score::memory::shared::OffsetPtr`, which stores a distance instead of an address,
and shared-memory containers that allocate from a `SharedMemoryResource`. It is the same reason the
benchmark's payload is a `std::array` and not a `std::vector`
([01](01-zero-copy-ipc.md#consequences-for-the-data-type)).

## Discovery without a daemon

A provider announces an instance by creating a flag file under
`/tmp/mw_com_lola/service_discovery/<service id>/<instance id>/`, and a consumer watches those
directories with `inotify` (`service_discovery/`). There is no broker process, neither for discovery
nor for data.

## Built for mixed criticality

When an ASIL-B provider has both ASIL-B and QM consumers, there are two control objects, one per
quality level, while the data object is shared read-only by all. `Allocate()` has to claim the same
slot in both. It starts with the ASIL-B control object, then tries the QM one, and releases and retries
if the QM slot is still referenced. After a maximum number of retries the provider assumes the QM side
is corrupted, ignores it, and keeps serving the ASIL-B consumers. So a faulty QM process cannot block an
ASIL-B one: the "freedom from interference" that ISO 26262 asks for.

## Built to survive crashes

Every proxy event records its subscription and each change of a reference count in a transaction log
inside the control object (`dependability/partial_restart/README.md`). If a consumer crashes while it
holds slots, it rolls its old log back when it restarts, and the slots are free again. The provider and
the other consumers carry on. The first version registered logs under an inter-process mutex; it was
dropped because a process that dies while holding the mutex is exactly the hard case. Registration is
lock-free now.

Two lock files in `/tmp/mw_com_lola/partial_restart/` hold this together:

- `existence-<service id>-<instance id>`: the skeleton holds an exclusive `flock` on it, so only one
  provider can own an instance.
- `usage-<service id>-<instance id>`: every proxy holds a shared `flock` on it for as long as it
  exists.

This explains the files the benchmark leaves in `/dev/shm`. When a skeleton stops offering, it deletes
its shared memory only if it can lock `usage-…` exclusively, meaning no proxy is connected
(`ShmRemovalStrategy` in `skeleton.cpp`). Otherwise it leaves the shared memory and the marker in place,
so the consumer can keep reading or recover. At the next offer, if the marker can be locked, the old
objects are deleted and created again, which is why leftovers never break a run.

- In two processes, the Master (provider of Topic_A) exits while the Reflector is still subscribed, so
  Topic_A's objects and `usage-…6433-00001` stay.
- In one process, `main()` destroys the Reflector before the Master. The Reflector stops offering
  Topic_B while the Master's proxy of Topic_B still exists, so Topic_B's objects stay.

To leave nothing behind in one process, the benchmark would have to destroy both proxies before
stopping either offer.

## Is any of this new?

Shared memory with slots and reference counts is the common core of zero-copy middleware: Eclipse
iceoryx and eCAL work along the same lines. What sets LoLa apart is the safety work around that core:
a separate control object per criticality level, crash recovery through transaction logs and lock
files, no broker process, and development under the S-CORE safety process (requirements, FMEA and FTA,
MISRA checks, sanitizer runs), all of it public. The 0.7.0 release notes say plainly that the safety
assessment is not complete.

## Sources

All at `score_communication` v0.7.0:

- [event_data_control_unit_design.md](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/dependability/event_data_control/event_data_control_unit_design.md):
  slots, status words, the lock-free algorithms, mixed criticality, shared-memory layout, local views
- [lola_binding_component_design.md](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/dependability/lola_binding_component_design.md):
  why notifications use a separate channel
- [unix_domain_engine.cpp](https://github.com/eclipse-score/communication/blob/v0.7.0/score/message_passing/unix_domain/unix_domain_engine.cpp)
  and [message_passing_service_instance.cpp](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/messaging/message_passing_service_instance.cpp):
  the system calls of a notification, who calls the handlers and in which order. For 0.1.1,
  [runtime.cpp](https://github.com/eclipse-score/communication/blob/v0.1.1/score/mw/com/impl/bindings/lola/runtime.cpp)
- [message_passing_service_unit_design.md](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/messaging/dependability/message_passing_service_unit_design.md):
  one channel per process, merged notifications
- [partial_restart/README.md](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/dependability/partial_restart/README.md)
  and [skeleton.cpp](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/skeleton.cpp):
  transaction logs, lock files, when shared memory is deleted
- [service_discovery/dependability/README.md](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/service_discovery/dependability/README.md):
  flag files and `inotify`
- [event_slot_status.h](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/event_slot_status.h)
  and [shm_path_builder.cpp](https://github.com/eclipse-score/communication/blob/v0.7.0/score/mw/com/impl/bindings/lola/shm_path_builder.cpp)
