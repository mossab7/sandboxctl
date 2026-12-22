# AppSBX remaining gaps

22 December 2026 · Linux x86-64 · Bubblewrap namespace backend

## Implementation update

The December 21 findings below are retained as the baseline. These results supersede the matching entries.

|Area|Verified now|Remaining work|
|---|---|---|
|Process tools|The original shell failed to find ps and sleep. The new bundle passed ps aux, ps -ef and a parent/child listing. A live host control stayed out of the guest.|Guest process counts depend on the applications actually running.|
|Resource ceilings|Cgroup checks passed in a private network namespace. The updated helper scopes the unprivileged workload after network setup and checks the invoking account.|Deploy the helper pair and test real egress, pressure and teardown on a dedicated host. No privileged networking changes were applied here.|
|Storage|The new home mount check rejects oversized and ordinary directories. A 2 MiB disposable volume returned ENOSPC while a second accepted writes.|Persistent volumes require administrator provisioning. No general quota for arbitrary directories.|
|Cache|The new cache command reports allocated and reclaimable dependency blocks. Cleanup retained referenced files and ignored symlinks.|No automatic eviction or deletion of old bundles and compiler builds.|
|Benchmarking|The standalone [runtime campaign](performance/README.md) ran both workloads at all four widths with overlap checks.|Warm latency was higher than in the previous run. Long sessions, tail latency and representative applications still need evaluation.|
|Graphics|EGL and GLES passed two-color checks. Desktop GLX still failed at context creation, stage 12. Mesa requested primary-device information and then tried the unavailable card node. Explicit iris selection also failed.|Keep the render-only device policy. Desktop acceleration and broader driver coverage remain open.|

### Digest inventory

Three local shared manifests contained 23,932, 3 and 23,932 entries respectively. Every entry had a 40-character hexadecimal hash field. The counts can include duplicate releases. Field length alone does not establish the algorithm or authenticate the publisher. The launcher records locally calculated SHA-256 values. No independently trusted checksums covering all launcher, game and auxiliary files were established. Keep enforcement on hold until an authenticated release index or signed publisher manifest and its trusted verification key cover the intended files.

The full AppSBX suite passed 147 tests. See [operator instructions](DIAGNOSTIC.md) for dependencies and limitations.

## December 21 baseline

**Decision.** Keep the current lightweight backend for tested headless and offscreen workloads. Hold claims of accelerated desktop compatibility, guaranteed resource capacity and sustained eight-instance operation. The clearest functional failure is hardware GLX context creation. For deployments that depend on bounded resource use, storage and resource enforcement come first.

This review uses current source and recorded tests. It includes no new runtime trials. Priorities reflect the impact on supported use cases. P1 blocks a specific deployment claim, P2 affects operational reliability or performance, and P3 covers measurement and documentation. Effort estimates are relative.

## P1 — Deployment limits

|Gap and evidence|Impact|Recommended work and acceptance test|Effort|
|---|---|---|---|
|**Desktop acceleration failed on the tested host.** Intel i915/iris passed EGL over GBM. Xvfb passed 2D checks. Hardware GLX failed during context creation.|An application can pass offscreen diagnostics and still fail to open an accelerated window. Desktop Electron and game performance remain unverified.|Reproduce on a supported desktop. Check context creation, hardware renderer, pixel readback, resize and clean exit with a representative application. Keep software mode explicit. Require no additional DRM devices or broader host mounts.|M–L|
|**Disk capacity is unenforced.** Import checks available space, but private homes have no per-instance quota. The profile capacity is nominal.|An instance can consume shared backing space needed by other instances.|Offer an optional filesystem-backed quota where supported. Report unavailable enforcement before launch. On a disposable volume, fill one private home to its limit and verify a second can still write, restart and read its data.|L|
|**CPU, RAM and task limits have restricted availability.** The CLI rejects requested limits outside stub mode. Verified scopes depend on a local systemd user manager and cgroup v2.|A deployment requiring both real network mode and resource ceilings cannot use this combination today. CPU bandwidth provides no dedicated cores and a memory ceiling reserves no RAM.|Define accounting for the workload and network helpers. Test each supported launch mode under pressure, including child processes and teardown. Reject unavailable limits before workload execution. Preserve the current rejection until verified.|M–L|
|**Payload authenticity coverage remains unresolved.** The Retro import loop checks file size and selected executable properties. Snapshot naming hashes the manifest. Reuse checks the destination directory and validates source entries without rechecking every stored payload.|These checks alone cannot establish publisher authenticity or detect every same-size change in stored content.|Keep digest implementation on hold. Inventory launcher, game files and public assets by release. Identify authenticated publisher metadata, signature trust roots and missing digests. Record coverage per payload class before choosing a policy. A future test should reject modified covered content on import and reuse.|M for inventory|

No authenticated digest source covering every payload was established in this review. A locally computed hash can support later change detection. Publisher authentication requires an independently trusted reference.

## P2 — Scale and maintenance

1. **Runtime cache growth (M).** Two desktop bundles fell from 772.15 to 337.55 MiB. Two EGL bundles fell from 425.09 to 205.29 MiB. The object store has no automatic eviction. Package upgrades can leave old objects behind. Add usage reporting and a dry-run cleanup plan. Verify concurrent builds, active bundles, interrupted cleanup and rollback across package revisions. Keep writable data private.
2. **First launch remains expensive (M).** A profiled desktop build took 2.722 s initially and 1.355 s for a second profile. Cached lookup took roughly 1–2 ms. Measure dependency traversal, copying and helper compilation separately on representative apps. Accept a change only if repeated end-to-end launches improve without stale dependencies or extra host access.
3. **Sustained density is unknown (M).** Eight concurrent jobs completed short tests. Run repeated longer sessions with realistic memory and storage pressure, staggered starts and interrupted jobs. Record failure counts, peak group memory, private-state integrity, cleanup and frame-time percentiles. Require no cross-instance writes or orphaned workloads.
4. **Graphics portability is unproven (M–L).** GLES 3 passed a limited trial. The batched readback experiment failed during sustained namespace testing and was removed. Keep synchronous validation. Qualify each additional driver and API separately, including unsupported-device behavior. Vulkan remains unverified.

## Performance evidence

Per-instance medians from the latest namespace campaign. Setup is serial wall time for the entire group. Warm ready starts after preparation. CPU rates count 120 million iteration loops per second. EGL rates count 512×512 frames with synchronous pixel checks.

|Jobs|Cold group setup, headless / EGL (s)|Warm ready, headless / EGL (ms)|CPU loops/s per job|EGL frames/s per job|
|---:|---:|---:|---:|---:|
|1|0.73 / 1.35|42 / 104|4.75|1,201|
|2|0.75 / 1.05|85 / 72|4.89|3,841|
|4|1.47 / 2.04|190 / 149|4.82|2,146|
|8|1.91 / 3.55|120 / 189|3.58|995|

At one job, the CPU and EGL rates reached approximately 98.5% and 99.1% of native. The two-job graphics rate and four-job headless startup are nonmonotonic. One batch per configuration on one host with a six-second sustained target cannot establish a scaling curve. Cold means fresh state with host caches left intact. The synthetic graphics loop excludes desktop presentation and input latency.

**P3 — Reproducibility (S–M).** The [older benchmark](NAMESPACE-BENCHMARK.md) covers only two widths and predates shared storage. The latest cross-backend harness lives in the separate MicroVM repository. Archive namespace-only raw results and a standalone replay command with AppSBX. Interleave native and sandbox runs, capture host and driver versions, and report medians and tail latencies across repetitions. Keep the production runtime independent of QEMU.

## Architectural boundaries

AppSBX shares the host kernel, executes on the host CPU and uses a real render node when hardware graphics is enabled. Profile labels do not provision an independent CPU, GPU, firmware or physical memory. Keep independent kernels and virtual devices in the separate VM project. Treat host display access as a separate trust decision.

## Evidence and review scope

- [Hardware capability matrix](HARDWARE-CAPABILITIES.md) and [diagnostic procedures](DIAGNOSTIC.md)
- [Preparation measurements and raw profile references](performance/README.md)
- [Scope enforcement](../appsbx/resources.py), [CLI mode restrictions](../appsbx/cli.py), [runtime object store](../appsbx/artifacts.py) and [payload import](../appsbx/app_store.py)
- Companion repository microvm-sandbox, files `results/lifecycle/REPORT.md`, `METHOD.md`, `namespace-headless.jsonl` and `namespace-graphics.jsonl`
- Previous AppSBX regression run passed 139 tests. The results establish coverage for those tests only. This report does not certify security against arbitrary workloads.
