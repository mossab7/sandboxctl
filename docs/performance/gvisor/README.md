# Offline gVisor evaluation, 22 December 2026

**Decision: retain Bubblewrap.** No runtime integration. The standalone sibling evaluation imports existing benchmark helpers from ../microvm-sandbox and reads ../sandboxctl only for the namespace comparator. Neither runtime imports this experiment.

The [measurements](TABLES.md) compare native, AppSBX (namespace), compact QEMU/KVM q35 (kvm), gVisor systrap (runsc) and gVisor using KVM as its interception platform (runsc-kvm). Only QEMU boots an independent Linux guest. All headless workloads used one identical binary. The graphics binary matched across the three accelerated paths. A separate surfaceless single-thread llvmpipe variant retained the draw and readback loop, required a software renderer and matched across native and runsc. Hardware rates and software rates are separate.

## Findings

- One job delivered about 3.06 CPU units/s on native and both runsc platforms. At eight, systrap reached 2.10 per job against native 2.75 and runsc-kvm 2.73. One run cannot establish platform superiority. AppSBX used about 38 MiB peak per job against about 65 MiB for runsc and 160 MiB for QEMU headless.
- Systrap beat this AppSBX sample on one warm launch but spent 303 ms of CPU reaching ready in the sustained run against AppSBX's 63 ms. Eight-way warm readiness was slower. No repeatable launch advantage was established.
- The runsc bwrap personality rejected --dev-bind (128). The same graphics binary without the device reached the render open and returned 20. No extra devices were granted. Software rendering achieved 612 vs native software 747 frames/s at width one, below the graphics goal. No accelerated gVisor result is claimed.
- The first rootless OCI attempt could not write a private bind as UID 1000. The bwrap personality worked with private 0700 homes and guest UID/GID 1000. It required /bin/sleep in its minimal image. Both platforms passed the [compatibility control](results/compatibility.jsonl). Systrap also passed repeated home ownership, signal/wait, procfs child lifetime, threading, application write rejection, absence of KVM and DRM nodes in the guest, and loopback-only interface checks. These are smoke tests of trusted programs. Desktop apps, Electron, live egress, production policies and hostile workloads remain unqualified.

## Method

One host and one batch per phase and width. CPU units are 120 million integer iterations. Graphics units are checked 512×512 frames. Cold and warm are median milliseconds from meter launch to workload ready, excluding sequential setup. Cold uses new state without flushing host caches. Warm starts a fresh sandbox over reused private storage. Other columns are medians per job during a separate sustained launch with a three-second steady target. CPU startup is cumulative scope CPU milliseconds through ready. Peak is charged cgroup memory including cache. Steady cores divide CPU seconds by wall seconds between markers. Missing counter samples at teardown give n/a. The eight-VM graphics batch initially skipped for memory headroom, then passed separately after memory recovered. The summary verifies matching hashes and all 12 groups. Some exploratory probes ran during baseline collection. Frequency, profile selection and background load varied. Treat the measurements as exploratory.

## Replay

Use the [official gVisor archive](https://gvisor.dev/docs/user_guide/install/) with SHA-512 matching archive.sha512, release-20261222.0 x86_64. Extract runsc and gvisor-bin together under bin. No Docker registration or system installation. The rootless [bwrap personality](https://gvisor.dev/docs/user_guide/personalities/bwrap/) ran with explicit network=none, directfs=false and no added capabilities. The parent meter uses a user systemd cgroup for each job. runsc skips creating its own nested cgroup. Never enable host networking as a fallback.

The commands below run from the independent gvisor-evaluation sibling directory. Only the evidence and summary generator are mirrored here. Use a fresh results directory. Set D to a trusted directory containing the headless cloud and graphics generic benchmark images from the MicroVM lifecycle method. The 8-way graphics retry is needed only when the baseline skipped it. Review results for skips.

```sh
bash baseline.sh "$D"
python3 checks.py "$D/graphics" >results/compatibility.jsonl
python3 pilot.py "$D/headless" results/runsc-headless.jsonl
python3 software.py results/llvmpipe.jsonl
python3 pilot.py "$D/headless" results/runsc-kvm-headless.jsonl --platform kvm
python3 summarize.py >TABLES.md
```
