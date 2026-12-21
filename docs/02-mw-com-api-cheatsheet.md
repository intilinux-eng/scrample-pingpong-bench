# 02 score::mw::com API cheat sheet

The calls the benchmark uses, next to the `ara::com` concept they correspond to. Signatures were
checked against the headers of `score_communication` **0.7.0** (S-CORE platform release v1.0.0).
The [last section](#what-changed-since-011) lists what differed at 0.1.1 and 0.6.0. Re-check after a
version bump.

## Build

| What | Value |
|---|---|
| Bazel dependency | `@score_communication//score/mw/com` |
| Headers | `score/mw/com/types.h`, `score/mw/com/runtime.h` |
| Required flags | `--config=host` in this repository (see `.bazelrc`) |
| Manifest | JSON file, passed to `InitializeRuntime` as a `RuntimeConfiguration` built from its path |

## Defining a service

There is no IDL or code generator. A service interface is a class template; the middleware
instantiates it once as a proxy and once as a skeleton.

```cpp
template <typename Trait>
class TopicAInterface : public Trait::Base
{
  public:
    using Trait::Base::Base;
    typename Trait::template Event<PingPongPayload> ping_{*this, "ping"};
};

using TopicASkeleton = score::mw::com::AsSkeleton<TopicAInterface>;
using TopicAProxy    = score::mw::com::AsProxy<TopicAInterface>;
```

The event name (`"ping"`) must match `eventName` in the manifest.

## Calls

All `Result` types have `has_value()`, `value()` and `error()`. `Result<void>` carries no value.

| Step | `ara::com` concept | `score::mw::com` call | Returns |
|---|---|---|---|
| Start the runtime | `ara::core::Initialize` | `runtime::InitializeRuntime(RuntimeConfiguration{path})` | `void` |
| Name an instance | `InstanceSpecifier` | `InstanceSpecifier::Create(std::string{name})` | `Result<InstanceSpecifier>` |
| Create a provider | skeleton constructor | `Skeleton::Create(specifier)` | `Result<Skeleton>` |
| Offer it | `OfferService()` | `skeleton.OfferService()` | `Result<void>` |
| Get a slot | `event.Allocate()` | `skeleton.event_.Allocate()` | `Result<SampleAllocateePtr<T>>` |
| Publish | `event.Send()` | `skeleton.event_.Send(std::move(sample))` | `Result<void>` |
| Discover | `FindService()` | `Proxy::FindService(specifier)` | `Result<ServiceHandleContainer<Handle>>` |
| Create a consumer | proxy constructor | `Proxy::Create(handle)` | `Result<Proxy>` |
| Subscribe | `event.Subscribe()` | `proxy.event_.Subscribe(max_sample_count)` | `Result<void>` |
| Get notified | `SetReceiveHandler()` | `proxy.event_.SetReceiveHandler(callable)` | `Result<void>` |
| Read | `GetNewSamples()` | `proxy.event_.GetNewSamples(callable, max_count)` | `Result<std::size_t>` |
| Stop | `Unsubscribe()` | `proxy.event_.Unsubscribe()` | `void` |
| Withdraw | `StopOfferService()` | `skeleton.StopOfferService()` | `void` |

The callable passed to `GetNewSamples` receives a `score::mw::com::SamplePtr<T>` by value.

## Things that are easy to get wrong

- **`Send(const T&)` also exists** and copies the object into a slot. Zero-copy means
  `Allocate()` followed by `Send(std::move(sample))`.
- **A received sample cannot be re-published.** A `SamplePtr` belongs to the event it came from.
  Forwarding data on another event means allocating there and copying.
- **Proxy and skeleton are move-only and have no default constructor.** Hold them in a
  `std::unique_ptr` or `std::optional`, and put them in their final place before registering a
  handler that captures `this`.
- **Register the handler before subscribing**, otherwise a sample that arrives in between is not
  announced.
- **`numberOfSampleSlots` must exceed what subscribers may hold.** With every slot referenced by a
  subscriber, `Allocate()` fails. The benchmark uses 5 slots and `Subscribe(2)`.
- **A receive handler can overlap with itself.** Notifications are dispatched on a pool of two
  worker threads (`kNumberOfLocalThreads = 2U` in `impl/bindings/lola/messaging/message_passing_service.cpp`),
  so the invocation for the next sample can start while the previous one is still returning. Proxy
  events and skeleton events are not safe for concurrent use. A handler that calls
  `GetNewSamples()`, `Allocate()` or `Send()` must take a lock first. The symptom of getting this
  wrong is rare, silent loss of samples. See [03, section 11](03-benchmark-design.md).
- **Runtime initialisation.** The benchmark passes the manifest path through
  `RuntimeConfiguration{score::filesystem::Path{path}}`. That overload exists unchanged from 0.1.1 to
  0.7.0. The command-line overload does not: see the last section.
- **`InstanceSpecifier::Create` takes a `std::string&&`.** Since 0.7.0 it is the only overload. A
  string literal, a `std::string_view` or a named `std::string` has to become a temporary
  `std::string` first.

## Manifest

Two parts, both required: `serviceTypes` describes the interface (service id, event ids),
`serviceInstances` binds an instance specifier to a concrete instance (instance id, binding `SHM`,
slots per event). `src/benchmark/etc/mw_com_config.json` is a minimal example with two services.
VS Code validates it against the upstream schema (configured in `.vscode/settings.json`).

## What changed since 0.1.1

Found while moving the benchmark from `score_communication` 0.1.1 (S-CORE v0.5.0-alpha) to 0.6.0
(v0.10.0) and then to 0.7.0 (v1.0.0). Only what touches this benchmark is listed; the release notes
of each version have the rest.

| Area | 0.1.1 | 0.6.0 | 0.7.0 |
|---|---|---|---|
| Runtime from the command line | `InitializeRuntime(std::int32_t, score::StringLiteral[])` | `InitializeRuntime(cpp::span<safecpp::zstring_view>)`; the `(argc, const char*[])` form is `[[deprecated]]` and `score::StringLiteral` is gone | `(argc, argv)` form removed; the span is now `cpp::span<const safecpp::zstring_view>` |
| Runtime from a manifest path | `RuntimeConfiguration(filesystem::Path)` | unchanged | unchanged (what the benchmark uses) |
| `InstanceSpecifier::Create` | `Create(std::string&&)`, plus a deprecated template for any string type | same | template removed: only `Create(std::string&&)` |
| Return type of `OfferService`, `Send`, `Subscribe`, `SetReceiveHandler` | `ResultBlank` | `Result<void>` (same `has_value()` / `error()` use) | `Result<void>` |
| Manifest schema | `ara_com_config_schema.json` | `mw_com_config_schema.json`; the benchmark's manifest validates unchanged | same file, plus an optional `e2e` block per event; the manifest validates unchanged |
| Shared-memory permissions | | the creating process's UID is added to `allowedProviders` automatically | no longer added automatically; the benchmark's manifest sets no `allowedProviders` and is not affected |
| Bazel flag `use_typedshmd` | `@score_baselibs//score/memory/shared/flags` | `@score_communication//score/memory/shared/flags` | unchanged |
| Tracing stub | `@score_communication//score/mw/com/flags:tracing_library=stub` | `@score_baselibs//score/analysis/tracing/generic_trace_library:implementation=…/stub_implementation` | unchanged |
| Overrides the root module must repeat | `rules_boost` (master branch), `trlc` (git commit) | same | none: communication uses the registry's `boost.*` modules, and `trlc` 3.1.2 is a registry version |
| Notification thread pool | `notify_event_handler.cpp`, 2 threads | `message_passing_service.cpp`, still 2 threads | unchanged, 2 threads |
