# Host Services

Open **Library → sandbox actions (…) → Host Services**. Search by name or
description. System and user units, both D-Bus scopes and individual Linux
processes are grouped separately. Search spans all pages. Each page shows up to
150 results. Use **Selected only** to review existing grants. A service can have several identities. A
grant for one identity does not automatically grant the others.

1. Check a row to add a placeholder. A heading's checkbox adds every match in
   that section as a placeholder and keeps existing grants. Clear it to remove
   them. The group buttons (Network, Operating system, Sound and devices,
   Desktop, D-Bus) open a menu that sets every running service in the group to
   **Disabled**, **Placeholder** or **Metadata broker**, replacing its previous
   access but keeping task names and chosen fields. Broker entries added this
   way share only state until you choose more. A group that would exceed the
   limit of 128 broker entries is left unchanged. Edit a selected row's task name if needed. Linux
   allows 15 bytes plus a terminating NUL. The editor uses a restricted ASCII
   alphabet and suggests a shortened name. Two tasks can have the same name.
2. For live data choose **Metadata broker** on the selected row. Only state
   is checked initially. Choose any combination of name, state, cumulative CPU
   time in milliseconds, resident memory in KiB and thread count.
3. Uncheck a row or choose **Disabled** to remove its grant. Click **Save**.
   Changes, including revocation, take effect on the next launch. Stop a running
   sandbox to end its existing access immediately.
4. Open **Process viewer** to see live guest PIDs, placeholders and approved
   host records. The optional simulation checkbox adds the existing example
   inventory at virtual time 1,000 ms. It creates no processes. Native tasks of
   any running sandbox appear without a setting, a grant or a relaunch.

**All applications in a sandbox share the same permissions.** Service names
can include user-defined information. Even a counter can reveal activity or
whether a service is running. Choose the least information needed. No host
process is started, restarted or signalled by the feature.

## Runtime and providers

The controller stores the allowlist in `host-services.json` in the profile
identity directory, outside the writable guest home. New profiles and
clones have no grants. An absent or empty policy keeps the normal launch path. The installer copies the
new modules and C source with the rest of AppSBX. An opted-in launch needs
a C compiler on first use and an executable temporary filesystem. Subsequent
launches reuse a private helper cached by source digest under the profile.
The controller copies it into a fresh launch directory. Each enabled profile
also has an unprivileged worker.

`appsbx.processes.query(*providers)` concatenates provider rows without merging
identities by name. The GUI reads a host-only launch record, or
finds the running controller by its identity directory, and walks the
registered PID namespace init's descendants. PID and start ticks distinguish
a registered placeholder from a later task. This is a best-effort snapshot.
Tasks can exit during a scan and restricted procfs permissions can omit rows.

| Source | Identity | What the viewer shows |
| --- | --- | --- |
| native | Guest PID | Kernel task including launch infrastructure |
| placeholder | Guest PID with a registered incarnation | Real sleeping task representing a simulated service |
| simulated | Fixture group and index | Existing Inventory query at the requested virtual time |
| host | Opaque launch-local ID | Only permitted metadata, never a guest PID |

The C supervisor runs after Bubblewrap has created the namespace and before
the application starts. It forks once per requested placeholder, sets Linux
`comm`, closes descriptors and blocks in `pause()`. Executable pages are shared
and private memory uses copy-on-write. Use `ps -eo pid,ppid,comm` or
`/proc/PID/comm` to inspect tasks. Command lines still identify the supervisor.
No procfs overlay or process syscall interception is used for these features.
Existing AppSBX identity mediation is unchanged.

The supervisor waits for child readiness before registering with the host.
It forwards termination to the payload, reaps exited children and kills and
reaps remaining placeholders on exit. Parent death also signals the children.
A failed fork aborts the launch. Existing task, CPU and memory limits apply
to the guest workload including placeholders. Budget for the launcher, helper
processes and threads too. There is a hard limit of 1,000 selected identities
in total, including at most 128 broker entries. This is not a general fork
limit for applications. Use the existing `--tasks` option for that.

## Broker and guest API

A controller starts one isolated Python worker per enabled profile. Each
worker runs its own asyncio loop outside the guest. No privileged daemon is
installed. A host-only advisory lock prevents duplicate registrations for one
profile. The only new mount is a temporary private directory bound read-only
at `/run/appsbx-services`. It carries the native helper, Python client and
owner-only bootstrap files. No host bus, procfs or service endpoint is mounted.

Before application execution the worker checks the registering process against
the staged executable, controller ancestry, guest init identity, peer UID,
bootstrap capability and expected child count. The launch key and task input
are retired. Metadata clients get a fresh 256-bit capability and an owner-only
socket. Each connection must also belong to the registered namespace tree.
Placeholder-only sessions close the listener after registration.
Normal shutdown, guest init exit and controller pipe EOF trigger cleanup.
A pidfd watches init on supported kernels. The controller and worker both own
cleanup paths in case either dies. A simultaneous hard kill or power loss can
leave private files. A new launch gets a new socket and credentials.

The host user, controller and kernel are trusted. This mechanism does not
protect against other host software running as the same account. A guest can
relay data it has been granted. Existing shared display and kernel limitations
in [the handover](HANDOVER.md) still apply.

Run these commands **inside a guest with metadata enabled**.

```sh
/run/appsbx-services/services list
/run/appsbx-services/services stats 0
/run/appsbx-services/services subscribe
```

For applications with Python, use the bundled module. Python is not required
in the guest for the native CLI.

```python
import sys
sys.path.insert(0, "/run/appsbx-services")
from service_client import requests

rows = next(requests())
if rows:
    print(next(requests("stats " + rows[0]["id"])))
for event in requests("subscribe"):
    print(event)
```

The wire format is a capability, one space, a command and a newline, with
one JSON line per response. Never log the capability. The server accepts only
`list`, `stats ID` and `subscribe` after registration. Unknown operations and
IDs return a denial. A subscription starts with the list and sends lifecycle
events only for state-authorized entries. Heartbeats arrive after five quiet
seconds. Refresh the list after reconnecting. Slow consumers can miss events.
There are 64 concurrent connections per launch, a 256-byte input line limit,
32 queued events per subscriber and a 15-second idle request timeout.

Systemd units and well-known D-Bus names follow their current main process
or owner. Direct process grants expire with their boot, PID and start ticks.
Discovery uses systemctl, busctl and procfs. The broker coalesces D-Bus
notifications and pidfd readiness for 200 ms, with a two-second fallback
refresh plus discovery time. System command timeouts and unavailable buses
can produce missing metrics or a stopped status. Short-lived changes may be
coalesced. CPU and RSS describe the primary process, not the whole cgroup.
CPU counters reset across restarts. Missing counters are omitted.

See [hardening results](HOST-SERVICES-HARDENING.md) and [original measurements](HOST-SERVICES-BENCHMARK.md).
