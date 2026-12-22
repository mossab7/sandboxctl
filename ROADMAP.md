# AppSBX roadmap

Goal: lightweight, configurable per-application isolation and explicit operating-system testing with near-native performance. Bubblewrap remains the default. MicroVM and the gVisor evaluation are independent. Preserve real Linux process queries and never broaden device, filesystem or network access for speed. No mandatory simulator or experimental runtime dependency.

## 2026-12-22 milestone tracker

|Priority / task|Status|Dependencies|Progress|Acceptance criteria|Evidence or benchmark|Blocker / next check|
|---|---|---|---|---|---|---|
|P0 virtual lifecycles|Implemented|Inventory, SystemFixture|Timed start, exit and usage events, service dependency validation and cumulative CPU accounting|Creation, termination, variable threads/RSS/CPU, validated service ordering and deterministic replay without workers|4 lifecycle tests and 11 fixture tests passed|Validate in separate guest profiles|
|P0 runtime evaluation|Measured, keep separate|Rootless runsc, matched binaries|Isolated sibling evaluation, private homes, loopback-only compatibility checks|Measure headless, graphics, resource use and scaling with unchanged boundaries|Both runsc platforms passed headless widths 1/2/4/8, ~65 MiB peak at one instance|Hardware flag rejected. Software reached 612 vs 747 native FPS. No integration.|
|P0 reproducible baseline|Measured|Lifecycle runner and meter|Fixed catalog benchmark, explicit 4 MiB I/O phase and shuffled startup matrix|Cold/warm, steady CPU, graphics, RAM, filesystem and concurrency 1/2/4/8. Explain launch variability|8 vs 32 logical CPU profile medians 53 vs 108 ms through exit|Original runs lacked profile records. Exact attribution remains open.|
|P1 instance integration|Active|P0 virtual lifecycle|Explicit file reader and guest tests available|Independent opt-in profiles, consistent time, real ps and procfs unchanged|Static guest tests passed|Exercise concurrent profiles|
|P2 initialization and storage|Queued|P0 baseline|Existing immutable dependency cache|Demonstrate lower cost without mutable sharing|Prior two desktop bundles 337.55 MiB|Measure redundant setup|
|P2 graphics|Open|Host driver support|EGL and GLES passed previously|Hardware context and pixel verification with render-only policy|Prior GLX failed at context creation|No card-node expansion|
|P3 isolation and reliability|Queued|P0 and P1|Private state tests exist|Negative mount, process, network and device tests, forced exits, cleanup, sustained parallel workloads|Prior 163 tests passed|Repeat on current revision|

Proposed gates are at least 97% native CPU and 95% native graphics throughput, at most 5 MiB additional simulation memory, 20 ms additional startup and 0.5% idle CPU per instance. No per-entry OS processes. Record measured scope and unknowns. An unsupported interface or an incomplete run cannot count as a pass.

[Backend comparison and measurement limitations](docs/performance/gvisor/README.md) · [All widths](docs/performance/gvisor/TABLES.md)

[P0 performance baseline](docs/performance/fixed/README.md) · [Startup investigation](docs/performance/README.md#profile-controlled-startup-investigation)

P0 gate check: CPU passed all four fixed-profile widths. EGL reached 93.3% at two jobs, below 95%. Other EGL widths met the target in this run. Single batches do not establish sustained guarantees.
