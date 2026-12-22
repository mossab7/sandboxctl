# Lightweight namespace results

AppSBX stays on Bubblewrap. No KVM, QEMU, guest kernel or VM image is required for namespace launches. For a render-only job, use the [offline EGL backend](DIAGNOSTIC.md#lightweight-offscreen-mode). The desktop launcher still uses the host display policy. EGL readback does not establish GLX support.

The same workload ran natively, on AppSBX and as a separate Linux guest. Measurements use five timed rounds at each concurrency after a two-instance warm-up. Times cover prepared launches, excluding bundle staging, image construction, hashing and measurement scope creation. CPU seconds and memory use fresh cgroup v2 scopes. Peak includes charged cache. The host was a Debian 12 Core i5-8350U laptop with Intel i915 and Mesa iris.

| Single-instance workload | Ready ms | Compute ms | Host CPU seconds | Peak MiB | Offscreen frames/s |
|---|---:|---:|---:|---:|---:|
| Native CPU | 2.2 | 384.2 | 0.418 | 36.8 | — |
| AppSBX CPU | 115.9 | 349.2 | 0.505 | 37.7 | — |
| KVM q35 CPU | 2607.5 | 376.2 | 2.991 | 175.2 | — |
| Native EGL | 7.5 | 425.3 | 0.584 | 58.1 | 1287.9 |
| AppSBX EGL | 199.5 | 376.9 | 0.742 | 71.4 | 1470.6 |
| KVM q35 EGL | 3092.7 | 408.5 | 4.330 | 337.6 | 548.9 |

The integer loop has a fixed checksum. The I/O phase initializes 32 MiB and synchronizes and rereads a 4 MiB private file. The graphics phase verifies a pixel on each of 240 measured 512×512 frames. Host scheduling and frequency varied. Native and AppSBX ranges overlap. These numbers do not predict game performance.

AppSBX throughput increased from 1.80 to 3.03 jobs/s for the CPU campaign and 1.01 to 1.50 for the EGL campaign with two jobs at once. The sandboxed programs checked application write rejection and private state ownership, including reuse on later launches. No claim is made about higher concurrency.

## Next priorities

1. Keep the headless path separate from display and browser assets. Require render-only access, zero desktop sockets and passing readback on supported GPUs.
2. Address deployment footprint. The isolated EGL closure still uses about 216 MiB per realm. Evaluate filesystem reflinks on supported hosts. Retain independent writable homes and never hard-link mutable application state.
3. Measure actual interactive frame pacing on a supported desktop. Keep the existing strict GLX failure result until the same path passes acceleration and readback. Do not expose control nodes or broaden host mounts.
4. Repeat multi-instance measurements at higher concurrency on a dedicated host with memory headroom. Validate private writes, teardown and pressure behavior before increasing supported density.
