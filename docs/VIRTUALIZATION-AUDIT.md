# Hardware profiles and virtualization audit

See [implementation results and the capability matrix](HARDWARE-CAPABILITIES.md) for subsequent host-level tests and fixes. This file preserves the original audit baseline.

## Decision

Keep the existing namespace runtime for bounded application workloads. First correct readiness reporting and define which resources a launch actually requires. Prototype a VM backend separately if the workload needs its own kernel, virtual block device, or guest-managed drivers. Do not grant broader device, host filesystem or network access as a compatibility shortcut.

## Evidence and scope

The checkout has 320 distinct catalog rows from five platform families. Four representative profiles ran through the normal Bubblewrap launch plan, one per class, selecting the largest logical CPU count and then memory and disk size within each class. All four passed thread completion, memory verification, private file write/read, host file comparison and X11 pixel readback. The guest uses a private Xvfb display and stub network. See [diagnostic usage and limits](DIAGNOSTIC.md).

| Class | Platform | Configured logical CPUs | Workers tested | Memory sampled | File sampled |
|---|---|---:|---:|---:|---:|
| Desktop | hp-elitedesk-800-g6 | 16 | 16 | 64 MiB | 976 KiB |
| Gaming desktop | asus-z690 | 20 | 16 | 64 MiB | 976 KiB |
| Laptop | lenovo-t14-g2 | 12 | 12 | 64 MiB | 976 KiB |
| Workstation | lenovo-p620 | 32 | 16 | 64 MiB | 976 KiB |

Full regression run had 123 passes and 3 PySide6 skips. No GUI launch, real egress, hardware-accelerated rendering, VM boot, game, or performance benchmark was run. The local QEMU 7.2.22 binary listed KVM, TCG and virtio-gpu PCI and GL devices. Neither /dev/kvm nor /dev/dri was available in the inspected environment. A compiled backend is insufficient evidence of working acceleration.

## Prioritized work

Effort S means localized changes, M means coordinated changes across runtime and tests, and L means a new subsystem or platform integration. These are proposals.

| Priority and evidence | Implementation and trade-off | Acceptance criteria |
|---|---|---|
| P0 · GPU readiness · S · high feasibility. appsbx/gui.py sets a constant ready label and requests hardware on every launch. appsbx/cli.py requires host display and a usable node. | Show unavailable, candidate, and verified states separately. Offer explicit software mode. Software may increase CPU use. Keep strict hardware requests fail-closed. | With no device the GUI never claims readiness. Software starts without DRM. Explicit hardware fails clearly. Verify via GUI tests with PySide6 installed. |
| P0 · Storage admission · M · high. appsbx/elf.py synthetic_df_script always reports zero used. appsbx/cli.py passes catalog size while appsbx/app_store.py creates writable copies that can consume real space. | Check backing storage and applicable quota on the controller before large imports and materializations. Budget temporary copies and concurrent operations. A conservative estimate may reject viable reflinks. | A constrained test volume refuses an oversized copy before publication. Inject mid-copy ENOSPC and verify the prior snapshot remains usable and retry succeeds. Do not expose backing paths to guests. |
| P1 · Render-node selection and cache · M · high for selection, driver-dependent for acceleration. appsbx/gpu.py takes the first accessible candidate before checking its driver. appsbx/elf.py keys GPU-specific cache reuse by Mesa driver despite staging device-specific files. | Validate all candidates under the existing render-only rules. Select deterministically or require a configured choice. Include selected device and driver file revision in cache invalidation. Additional startup validation and cache space are required. | Mock an unsupported first and supported second device, two same-driver devices, device removal and a driver update. No stale reuse, control nodes, or unrestricted host directories. |
| P1 · Graphics functionality · M · conditional. The [earlier GPU report](../GPU-BENCHMARK.md) recorded GLX initialization failure and a separate GTK image-loading failure. Neither was reproduced here. | Add an opt-in accelerated drawing test with frame readback and backend confirmation on dedicated hardware. Separately test GTK image decoding, Wayland and Xwayland startup. Preserve the software baseline. | Verify frames and backend for each supported device/display pair. A software-rendered frame cannot pass the acceleration check. Record unsupported combinations explicitly. |
| P1 · Configuration ownership · M · high. appsbx/profile.py requires legacy synthetic sizing fields. appsbx/identity.py generates or reloads catalog hardware and appsbx/cli.py uses identity disk size. The diagnostic accepts hardware JSON only. | Introduce a versioned effective resource plan separating launch policy, catalog metadata and enforceable allocations. Warn on unused legacy inputs and migrate explicitly. Migration adds compatibility work. | Golden tests cover new, persisted, legacy and conflicting inputs. Preview and launch consume the same plan. Reload preserves existing identities. |
| P1 · CPU, memory and process budgets · M · conditional on delegation. appsbx/runtime.py isolates namespaces but the reviewed launch path sets no per-realm CPU or memory budget. Thread completion does not establish CPU entitlement. | Add opt-in delegated cgroup limits distinct from catalog sizes. Reject unsupported mandatory limits. Tight limits can cause throttling or application termination. | Under controlled load, two realms stay within independent budgets. A forced memory failure remains confined. No privileged host controller is exposed. Cleanup releases each group. |
| P2 · Network and audio · M · conditional. appsbx/network.py defines loopback-only stub and selected real IPv4 egress. IPv6 real egress is explicitly unsupported. appsbx/cli.py disables audio output. | Keep these defaults. Add a private local service fixture for network-dependent tests. Only add playback through a constrained broker if required. Both features add maintenance and runtime overhead. | The fixture works offline with no external route. Unsupported network policies fail closed. Audio-off makes no host connection. Any playback pilot excludes capture and tests disconnection. |
| P2 · Device scope and VM pilot · L · conditional. The namespace backend provides no general virtual machine, guest firmware, virtual sensor bus or independent guest kernel. Catalog declarations alone do not provide physical device semantics. | Use an opt-in VM for workloads requiring kernel-managed devices. Support only devices backed by a tested virtual implementation. Image lifecycle, startup and memory costs increase. | Boot a disposable guest, run the same workload, verify private disk reset and network policy, then compare performance and teardown with the namespace baseline. Unsupported device requests fail before launch. |

## Backend selection and performance gates

- **Namespaces with resource controls** are the lowest-change option. [Linux cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) provides CPU and memory controls. These regulate consumption without supplying a separate kernel.
- **QEMU with KVM** is the preferred full-system pilot on a capable host. **TCG** supplies software CPU emulation for compatibility tests. Measure its cost before considering interactive workloads. See [QEMU system emulation](https://www.qemu.org/docs/master/system/introduction.html).
- **Virtio-gpu** offers a 2D starting point and accelerated options with additional host and guest requirements. Evaluate virgl on a dedicated runner before considering more complex graphics stacks. Keep renderer permissions minimal. See [QEMU graphics backends](https://www.qemu.org/docs/master/system/devices/virtio/virtio-gpu.html).
- **VFIO assignment** requires an appropriate IOMMU group and device ownership plan. Reserve it for dedicated equipment because sharing and reset constraints conflict with concurrent desktop realms. See [Linux VFIO](https://docs.kernel.org/driver-api/vfio.html).

For each candidate use identical input data, display resolution and application build. Record cold and warm startup separately, peak resident memory, CPU consumption, frames per second, p95 frame time and failure count over at least five runs at one and two concurrent realms. Proposed release gate for changes to the existing backend is no more than 10% regression in median startup or p95 frame time, no new isolation failures and no silent backend substitutions. Set a separate VM budget after the first measurements. These targets have not been measured.
