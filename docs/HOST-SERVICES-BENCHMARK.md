# Host Services implementation and benchmark report

**Historical baseline.** See [integration and hardening results](HOST-SERVICES-HARDENING.md) for the current worker design.

Measured on 28 December 2026 using Debian 12, Linux 6.1.0-52-amd64,
Python 3.11.2, Intel Core i5-8350U, 8 logical CPUs and 7.5 GiB RAM.
The machine was shared. These are observations from one development host,
not capacity guarantees. See [architecture, permissions and API](HOST-SERVICES.md).

## Placeholder measurements

The workload used the production C supervisor in a Bubblewrap PID, user and
network namespace with a read-only system userspace and no game. The zero row
includes the supervisor. Normal disabled launches bypass it entirely.

| Tasks | Startup ms | CPU ms over 2 s | RSS KiB | PSS KiB | Kernel delta KiB | Known PID scan ms | Guest ps ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 23.72 | 0 | 0 | 0 | 472 | <0.01 | 5.70 |
| 10 | 26.15 | 0 | 7,560 | 440 | 1,396 | 0.71 | 7.31 |
| 100 | 25.77 | 0 | 71,600 | 3,500 | 9,248 | 5.35 | 19.90 |
| 1,000 | 249.70 | 0 | 716,284 | 32,368 | 92,212 | 47.88 | 131.43 |

- Startup measures spawning Bubblewrap through publication of the ready
  registry. It excludes compilation, broker setup and game startup. Each row
  is a single run. Earlier development runs reached 532 ms for 1,000 tasks.
  Small differences between 10 and 100 tasks fall within run-to-run noise.
- Idle CPU sums user and system tick changes from procfs. Zero means below
  the accounting resolution. It excludes the host controller and viewer.
- RSS and PSS sum placeholder `smaps_rollup` values. RSS counts shared pages
  repeatedly. PSS apportions them. At 1,000 tasks the PSS total was 31.6 MiB.
- Kernel delta is the change in the dedicated cgroup v2 `memory.stat` kernel
  counter from before spawn to 350 ms after registration. It includes the
  namespace and support processes. Counter batching and prior cleanup add
  noise. Subtracting the zero-task observation gives roughly 89.6 MiB of extra
  kernel memory for 1,000 tasks. Budget for kernel costs and task limits.
- Known PID scan is the median of 20 host reads of the full registered list
  using the same stat parser as discovery. Guest enumeration separately ran
  `ps -eo pid=,comm=` 20 times at each size and verified all representative
  names each time. This includes process startup, formatting and pipe output.
  The harness verified supervisor exit and disappearance of all placeholder PIDs.

## Metadata broker

Each guest opened persistent Unix stream connections, issued a warm-up request
per connection and then made 1,000 serial cached stats requests per connection.
The selected process allowed state, threads, CPU time and RSS. Different
profiles used separate PID namespaces, capabilities, sockets and broker loops.
The timing includes client scheduling and socket round trips. It excludes
initial authentication, service discovery and connection setup.

| Sandboxes | Total connections | Requests/s | Median µs | p95 µs | Controller RSS growth KiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 6,202 | 147 | 241 | 692 |
| 1 | 8 | 10,039 | 762 | 1,030 | 764 |
| 4 | 16 | 3,270 | 2,004 | 18,108 | 3,160 |

Memory is the change in the Python controller's RSS after warm-up, excluding
guest processes. It includes Python thread and startup allocations. Controller
PSS changed by −1,152, −1,082 and +198 KiB respectively as new interpreters
shared library pages. These deltas cannot isolate per-broker PSS. Four loops
shared a single Python process in the harness. Production launches normally
use a separate controller per sandbox. The higher p95 under contention matters
for interactive use. Prefer a list snapshot and lifecycle subscription over
high-rate polling. These measurements do not cover large allowlists, systemd
discovery cost or subscription fan-out.

## Verification

The full suite completed in 119.406 seconds. Of 257 tests, 256 passed and
one hardware GLX test required an authorized hardware X11 display and was
skipped. All 11 new tests passed. They include a guarded AppSBX stub launch,
simultaneous metadata and placeholders, a different PID namespace given the
correct socket and token, denied operations and fields, a live process exit,
simulated PID reuse and restart, signal cleanup, discovery and GUI persistence.
A separate temporary systemd user unit produced a restart notification in
241 ms from the restart request. It was stopped after the check. No existing
service was restarted.

A live offscreen GUI check found a PySide6 6.12.0 reference-count issue
when hiding hundreds of individual tree items under Python 3.11. The dialog
now rebuilds matching rows through the model. A repeat run performed 100
searches over 520 entries, restored both modes from disk and exited cleanly.
Separate guest checks verified field filtering using the Python client with
live systemd and D-Bus identities, and a native-only viewer launch.

The suite found no isolation regression in tested paths. There was no live
Ankama session, privileged online launch of this feature, independent security
audit, physical PID wraparound test or distribution matrix. Existing display
and shared-kernel risks remain. Metadata access belongs to the whole sandbox.
Use a VM for untrusted software that may be harmful.

## Reproduction

Run from the checkout with cgroup v2, a systemd user session, Bubblewrap,
procps, a C compiler and enough free memory and tasks. The largest run
creates 1,000 real children. Use a disposable test host with capacity.
The benchmark does not need root.

```bash
systemd-run --user --scope -q -p TasksMax=1500 python3 scripts/benchmark-services.py
systemd-run --user --scope -q -p TasksMax=1500 python3 scripts/benchmark-services.py --enumerate
for load in "1 1" "1 8" "4 16"; do
    systemd-run --user --scope -q -p TasksMax=1500 python3 scripts/benchmark-services.py $load
done
QT_QPA_PLATFORM=offscreen ~/.local/share/appsbx/app/.venv/bin/python -m unittest discover -v -s tests
```
