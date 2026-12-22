# P3 isolation and sustained workload checks

22 December 2026. The tests use disposable local inputs, Bubblewrap and offline networking. No changes were made to the privileged helper or host network. The measurements were collected during the P3 audit before the display and shared-game directory fixes. Neither audited optional mount was used by the measured headless or offscreen workload.

## Isolation results

Four initial failures were reproduced on disposable paths. A caller could supply a display from another instance, validation followed a replaced X11 directory, cleanup followed a replacement displays directory, and creating a shared game mount parent could follow a link in a writable home. The last two could affect files outside the intended instance. The tests used paths created solely for these checks.

- Plan construction requires a controller-marked Xvfb directory under the selected instance. The display allocator uses a no-follow directory walk before permission changes. Validation checks directory and marker ownership and private permissions. Cleanup uses a pinned parent directory, checks the session inode and marker, and leaves malformed owner records untouched during orphan collection.
- Shared game source files and mount destination components are checked without following symlinks. Permission changes on the parent use its open descriptor. This is a preflight check. Bubblewrap still receives paths and the controller account must be trusted to keep its launch state stable.
- Two simultaneous headless guests checked their own private markers and the absence of the other marker, rejected an application-directory write and enumerated loopback-only interfaces. The checks also required the absence of DRM, KVM, sound, input, Docker and system bus paths. They did not attempt any external connections.
- A guest child held a filesystem lock. The controller checked that the lock was held, sent SIGKILL to the first Bubblewrap process and SIGTERM to the second, then verified each lock was released within five seconds. The second guest stayed alive across the first termination. The test does not certify power-loss recovery or cleanup after killing every possible desktop helper.

Run `python3 -m unittest discover -s tests -p test_isolation_boundaries.py -v` from the repository root. Requires a C compiler and working unprivileged namespaces. This complements the existing private-home, PID, VNC loopback, resource-scope, storage and device checks. Real selected-egress networking, a hostile host controller and long-running desktop sessions remain outside the test scope.

## Eight concurrent jobs

Each row is one batch of eight jobs per phase, with three launches per instance and a 30-second sustained target. Values are per-job medians. Startup excludes bundle preparation. Peak is memory charged to the job's cgroup including cache. The I/O interval covers a 4 MiB write, fsync, immediate reread, verification and close. The CPU rate counts 120 million integer iterations per unit. EGL rates are checked 512×512 frames per second.

|Workload|Cold ready ms|Warm ready ms|I/O ms|Peak MiB|Steady rate|Common steady interval s|
|---|---:|---:|---:|---:|---:|---:|
|Native CPU|3.13|2.50|99.34|36.79|2.84|29.92|
|AppSBX CPU|479.31|537.50|48.82|37.72|2.96|30.02|
|Native EGL|12.77|14.04|75.98|37.06|982.00|29.90|
|AppSBX EGL|215.59|569.38|85.92|38.11|972.55|29.95|

Both workloads met the throughput gates for this run. CPU measured slightly above native in separate batches. This does not establish a speedup. Load, scheduling and cache state varied, including concurrent development work. The two-instance EGL result below target in the earlier campaign and the high warm latency remain open. This is a short sustained test, not a multi-hour soak.

### Reproduction

Run from the repository root with fresh output paths and the same validated render node. The runner aborts if memory headroom is insufficient. Keep the same binary digest for both backends within each workload.

```sh
for backend in native namespace; do
    python3 scripts/benchmark-runtime.py "$backend" "$backend-headless.jsonl" --seconds 30 --widths 8
done
for backend in native namespace; do
    python3 scripts/benchmark-runtime.py "$backend" "$backend-graphics.jsonl" --seconds 30 --widths 8 --render /dev/dri/renderD128
done
```
