# Host Services integration and hardening

28 December 2026 · Debian 12 · Linux 6.1.0-52-amd64 · Python 3.11.2 · Intel
i5-8350U · 8 logical CPUs. Measurements are from a shared development machine.
See [configuration and API](HOST-SERVICES.md) for the user interface and
[original benchmark](HOST-SERVICES-BENCHMARK.md) for historical numbers.

## Security and lifecycle review

Both features and native-only viewing remain off by default. No kernel,
privileged network helper, guest procfs or syscall policy changes are required.
The review covered the launch plan, profile data, socket, worker, C supervisor
and viewer. The host account and its configuration are trusted. All software
in one sandbox shares its grants. Metadata recipients can relay what they
receive. Revocation takes effect at the next launch.

| Finding | Change and evidence |
|---|---|
| The first successful registration determined the namespace. The same key stayed live. | Require a private PID namespace, verified controller ancestor, staged executable inode, UID and init identity. Retire task input and rotate the key before starting the payload. Check socket and key modes. A second real PID namespace with the live key and socket received no data. |
| A stable service name can change owners while procfs is being sampled. | Recheck systemd and bus ownership after sampling. Drop ambiguous records. Check start ticks after opening pidfds and around peer verification. Tests model ownership changes and reused PIDs. No physical PID wraparound was induced. |
| Startup failure could bypass pidfd cleanup. Unfinished frames could be treated as requests. | Close descriptors and cancel handlers even on startup failure. Require newline framing and enforce size, connection, queue and timeout bounds. Reject unknown actions, wrong credentials and ungranted fields. Lookup uses cached launch-local IDs only. |
| A killed controller could leave a socket, live registry or monitor. | Use a separately supervised worker with a private EOF pipe, guest-init pidfd, child monitor parent-death signal, profile lock and cleanup on both sides. Tests kill a disposable controller, interrupt supervisor setup after one fork, reject duplicate launches, disconnect subscribers and force guest exits. |
| A sleeping child could retain high-numbered descriptors on older libc. | Use the Linux close-range syscall when available, with a descriptor-limit fallback. Sleepers execute no host service binary and receive no host PID. The supervisor signals its own namespace children only. |

The C helper runs inside Bubblewrap after namespace setup. It forks actual
kernel tasks that inherit existing cgroup limits. Matching a task name does
not connect the task to a host service. In a live check, a disposable systemd
user unit retained its PID through guest startup, changed only on an explicit
test restart and remained running after guest shutdown. The guest saw a
restart event in 405 ms. A D-Bus grant in that guest returned only thread
count and envelope fields. The fixture was stopped after the check.

No tested path disclosed unauthorized metadata or elevated privileges. This
is a bounded engineering review. PID and ownership snapshots are not atomic
across the kernel and service managers. Cached information can lag transitions,
brief restarts can coalesce and a lost bus can look like a stopped service.
Restricted host procfs or an unusual reparenting chain can block registration.
The host display and shared-kernel risks in [the handover](HANDOVER.md) remain.

## Throughput and accounting

Three trials per cell, 1,000 serial cached stats requests per persistent guest
connection. Each column gives the median of the three trial values. The
comparison keeps 16 connections constant in the last two rows. Startup and
authentication are outside the timed request interval.

| Profiles / connections | Before req/s | After req/s | Before p50 µs | After p50 µs | Before p95 µs | After p95 µs |
|---|---:|---:|---:|---:|---:|---:|
| 1 / 8 | 9,091 | 9,772 | 823 | 792 | 1,201 | 1,073 |
| 1 / 16 | 8,927 | 9,898 | 1,721 | 1,596 | 2,265 | 2,170 |
| 4 / 16 | 3,075 | 26,218 | 2,014 | 559 | 18,506 | 795 |

The original 10,039 to 3,270 drop reproduced. The old harness placed four
loops in threads of one Python interpreter. Real GUI launches already had
separate controllers. The **8.5× throughput gain** applies to this shared
harness. It should not be projected onto four independently launched GUI
instances. Each opted-in sandbox now has a separate interpreter for its loop
and cleanup. Python 3.11+ uses timeout contexts to avoid two extra tasks per
request. Python 3.10 keeps the bounded wait fallback. Responses stay cached.
A scheduling yield protects other clients from a pipelined sender.

In a separate profiled 4 / 16 run, 16,000 requests produced only 32 baseline
packet encodes. Explicit lock acquisition took 0.002 aggregate seconds.
The old loops created 32,120 tasks. The largest accumulated times were socket
send (11.06 s), epoll (8.98 s) and receive (3.27 s). With separate workers
the corresponding values were 0.14, 3.95 and 0.57 s. These are summed
profiler wall times including scheduling and interpreter reacquisition.
They do not measure pure kernel cost. Reducing the old interpreter switch
interval to 0.2 ms decreased profiled throughput from 2,333 to 1,236 req/s.
No global scheduler tuning was applied. The data implicate cross-thread
scheduling overhead. They cannot uniquely attribute time to the GIL.

The tradeoff is an extra worker per enabled profile. Median aggregate worker
PSS was 52,094 KiB at 4 / 16, about 12.7 MiB each, in addition to the
controller. Controller-only RSS comparisons would conceal this cost.
Discovery with a large allowlist and event fan-out were not throughput-tested.

## Launch and workload cost

Six trials per mode. The guest starts Python in a private Bubblewrap namespace,
checks the broker when enabled and hashes 8 MiB of generated data. The workload
column is median elapsed time for the computation after warm startup. Cold
profiles compile the C helper. Warm profiles reuse the private cached helper.

| Configuration | Previous cold ms | Current cold ms | Current warm ms | Workload ms |
|---|---:|---:|---:|---:|
| Disabled | 57 | 60 | 51 | 34.5 |
| 10 placeholders | 315 | 443 | 170 | 34.5 |
| Broker | 333 | 491 | 239 | 34.2 |
| Both | 332 | 501 | 204 | 34.4 |

First launch regressed with worker isolation. Reusing a helper avoids repeated
compilation. The small workload does not establish game or graphics performance.
The different warm broker startup times are subject to scheduling noise.

| Placeholders | Registration ms | PSS KiB | Summed RSS KiB | Kernel delta KiB | Known PID scan ms |
|---:|---:|---:|---:|---:|---:|
| 0 | 17.1 | 0 | 0 | 496 | 0.00 |
| 10 | 11.1 | 470 | 7,560 | 1,484 | 1.34 |
| 100 | 69.2 | 3,900 | 69,200 | 8,868 | 5.68 |
| 1,000 | 229.7 | 32,316 | 704,316 | 88,204 | 51.74 |

Registration excludes worker preparation. Idle CPU tick deltas were zero over
two seconds for all sizes. Kernel memory uses the cgroup v2 kernel counter,
which includes support processes and accounting noise. At 1,000 tasks the
extra cost over zero was about 86 KiB per task. Real Linux tasks require
individual kernel stacks, task structures and page tables. Retaining fork,
copy-on-write and blocking waits preserves independent process semantics.
No reliable kernel-memory improvement is claimed. Use fewer placeholders
or the existing synthetic inventory when genuine PIDs are unnecessary.

## Integration and reproduction

The Host Services dialog lists up to 150 matches per page, with search across
all pages and a selected-only view. Sorting and case folding happen when
discovery completes. Closed dialogs release their parent-owned widgets.
With 5,000 generated entries, initial population fell from 198 to 31 ms and
median broad search from 177 to 15 ms over 20 edits. Tests selected a row
on another page, filtered, saved and checked profile isolation.

A temporary HOME received a fresh per-user install followed by an update.
The state sentinel survived, the launcher wrapper was executable and all
20 service tests passed from the installed copy with PySide6 6.12.1. System
packages, network helper installation and launcher download were explicitly
skipped. The developer environment used PySide6 6.12.0. Real privileged
launches with the new broker, game sessions, Ubuntu AppArmor, Python 3.10
fallback timing and other distributions remain unverified.

Raw results for both versions are in [performance/host-services](performance/host-services/).
The earlier threaded implementation was experimental and is excluded from
the candidate. The commands below measure the current implementation.
See [RC validation](RELEASE-CANDIDATE.md) for the five-mode desktop workload.

Use Python with PySide6 for GUI checks. For the 1,000-task run allow sufficient
memory and task capacity. Run on a disposable Linux user session.

```bash
for trial in 1 2 3; do
  python3 scripts/benchmark-services.py 1 8
  python3 scripts/benchmark-services.py 1 16
  python3 scripts/benchmark-services.py 4 16
done
python3 scripts/stress-services.py
python3 scripts/benchmark-services-ui.py
python3 scripts/stress-services.py --warm
python3 scripts/stress-services.py --parallel 6 --rounds 20
python3 scripts/stress-services.py --soak 600
systemd-run --user --scope -q -p TasksMax=1500 python3 scripts/benchmark-services.py
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -v -s tests
```

The hardware test additionally needs an authorized hardware X11 display and
`APPSBX_TEST_GLX=1`.

## Final verification and readiness

All **266 tests passed in 127.145 seconds** with the hardware test enabled.
The default run passed 265 and skipped that one test. The six-way stress
run used 80 fresh launches, 20 per configuration, alternating batches of
normal and forced exits. All 40 forced exits completed. The harness checked
registered PID/start identities, private mount folders and live records
after teardown. No leftover placeholder or broker resource was detected.

| Mixed workload | Fresh socket queries | Processes / FDs | RSS start → end KiB | PSS start → end KiB | CPU time |
|---|---:|---|---:|---:|---:|
| 600.35 s worker integration build | 1,193 | 16 / 34 | 72,112 → 68,996 | 38,586 → 37,579 | 4.88 s |
| 180.09 s final build | 358 | 16 / 34 | 71,968 → 72,132 | 35,395 → 35,358 | 1.38 s |

The first soak began before final capability rotation, ownership checks and
temporary-directory cleanup changes. The shorter repeat used the final code.
Each sampled the harness, worker, Bubblewrap, ten placeholders and guest
together about every 30 seconds. Process and descriptor counts stayed
constant at sample points and returned to one harness with four descriptors.
CPU usage averaged about 0.8% of one core including the guest requests.
PSS fluctuates with other interpreters. These runs provide no evidence of
sustained growth, but cannot exclude slow leaks or replace overnight testing.

**Readiness decision.** Suitable for controlled opt-in testing on the tested
host. Keep both features disabled by default. Require deployment-specific
validation of real-network authorization, representative game sessions,
longer soak periods and restricted procfs configurations before broad rollout.
The process and memory cost of hundreds of real tasks should be budgeted
explicitly. This work does not certify isolation against malicious software.
