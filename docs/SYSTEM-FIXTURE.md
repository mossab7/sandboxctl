# AppSBX virtual system fixture and guest observations

22 December 2026

**The fixture is a model for cooperating test applications.** A guest can read a snapshot supplied as test data. Standard Linux queries continue to use the existing AppSBX runtime. The model does not boot an operating system, start services, install a service manager, change hardware or allocate resources to simulated tasks.

## Reproduce the example

From the AppSBX root, run the following commands with Python 3.10 or newer.

```sh
python3 -m appsbx.system_fixture --at-ms 1500
python3 -m appsbx.system_fixture --at-ms 499 --summary
python3 -m appsbx.system_fixture --stdin --at-ms 1500 <<'JSON'
{
  "system": {"name":"test-lab","os":"linux-test","release":"v1"},
  "hardware": {"cpu":"test-cpu","cores":2,"memory_mib":512,"disk_mib":4096,"gpu":"test-display"},
  "disk_used_mib": 256,
  "groups": [
    {"name":"test-root","owner":"controller","rss_mib":8},
    {"name":"queue","parent":"test-root","rss_mib":16,"cpu_ms_per_s":25},
    {"name":"worker","parent":"queue","count":4,"threads":2,"start_ms":500,
     "rss_mib":32,"cpu_ms_per_s":250}
  ],
  "services": {"dispatcher":"queue","pool":"worker","archive":null}
}
JSON
```

Use `SystemFixture(config).summary(at_ms)` for totals or iterate over `SystemFixture(config).snapshot(at_ms)` for the complete inventory. Output is newline-delimited JSON. Every row has a synthetic flag and a kind of system, service or process. Applications may include the generated file in their read-only test application directory. There is no automatic registration or guest mount.

The configuration uses simple identifiers starting with a letter and followed by letters, digits, underscores or hyphens, up to 64 characters. The CLI accepts up to 1 MiB of UTF-8 JSON. All example top-level fields are required. The [process model](PROCESS-ENVIRONMENT.md) documents group fields and limits.

## Consistency

Each service references an existing process group or is disabled with null. Before the group's start time it is pending with zero instances. At its start time it runs with the group's instance count. Multiple service labels referencing a group never multiply resource usage. CPU time rounds down per instance before aggregation. Only the hardware record defines the core and RAM budgets. Disk occupancy is configured independently. All values refer to virtual time.

|Default snapshot|499 ms|1500 ms|
|---|---:|---:|
|Pool state|Pending|Running|
|Pool instances|0|4|
|Processes / threads|2 / 2|6 / 10|
|Used / free RAM, MiB|24 / 488|152 / 360|
|CPU demand / available capacity, ms per second|25 / 1975|1025 / 975|
|Cumulative CPU time, ms|12|1037|
|Used / free disk, MiB|256 / 3840|256 / 3840|

RAM is additive private RSS. There is no shared-page, cache, dynamic disk or kernel scheduler model. CPU and GPU labels describe the test scenario. They do not select devices or set cgroup limits.

## What a target sees

The integration test used two applications in a disposable headless AppSBX profile with stub networking. Both received the same read-only fixture files. The controller explicitly staged jq for this test. The ordinary process test ran separately with a live host control.

|Query or consumer|Observed behavior|
|---|---|
|Guest jq application|Parsed both snapshots and verified the synthetic labels, RAM capacity, task count, summed CPU time, summed RSS and pool size.|
|Guest shell with the fixture present|Read the test-lab record. Neither the ps command names nor numeric procfs command names contained the synthetic groups. Both included the shell application.|
|Plain ps, ps aux, ps -ef and ps -eL|Reported actual guest tasks or threads. The listing tool itself can appear while it runs. The live host control was absent from the full argument listings.|
|Numeric /proc directories, self and child status|Reported actual guest membership and parent relationships. Simulated string IDs do not have PID directories.|
|/proc/cpuinfo, /proc/meminfo and /proc/uptime|All returned nonempty first lines from the existing AppSBX runtime. The fixture does not drive these files. The check did not establish any numerical match to the model.|
|systemctl, uname and free|Unavailable by shell command lookup in the tested bundle. No service manager is started.|
|top, pgrep and pidof|Unavailable in the separate minimal process diagnostic. Other application bundles may supply their own tools.|

The model never queries the host to populate records. The isolation checks cover a marked host process and private homes. They do not establish that every kernel, driver or system-information interface is isolated. No change was made to the normal launch path, process reporting or supported hardware interfaces.

## Validation and cost

```sh
python3 -m unittest discover -s tests -p test_system_fixture.py -v
python3 -m appsbx.diagnostic --processes --isolation
```

Guest integration requires /usr/bin/jq, Bubblewrap, procps, coreutils and usable user namespaces. The jq test skips when jq is absent. The simulator itself uses only the Python standard library.

A two-group model of 100,000 tasks and one service averaged about 2.2 microseconds per summary over 100,000 calls and 133 milliseconds per streamed pass over five passes on this host. A separate tracemalloc run measured about 3.7 KiB of incremental peak traced allocation for model construction and counting streamed rows. These observations exclude interpreter startup, input creation, JSON serialization and consumer storage. Summary work scales with group count. Streaming retains group and service definitions plus the current row. Collecting all output in a list or using jq slurp consumes additional memory proportional to output size.

[Opt-in process queries](PROCESS-QUERIES.md) covers Python, CLI and guest file readers.

## Timed profiles

The [timed profile](../fixtures/timed-system.json) exercises two services. Replay it with `python3 -m appsbx.system_fixture --stdin --at-ms 2000 < fixtures/timed-system.json`. Each group may define an exclusive end_ms and a sorted list of changes with absolute at_ms and updated threads, rss_mib or cpu_ms_per_s. The base example above remains static after startup. Timed groups disappear from queries at exit. A new group can start in the same instant and reuse the released resources. Children must stay within the parent's lifetime. The root stays active.

A service may use a group name, null, or an object containing group and requires. Dependencies must be acyclic and active throughout the dependent service's lifetime. An invalid schedule is rejected before playback. Stopped services have zero instances. CPU demand is integrated across changes before rounding each instance to milliseconds. The cpu_ms summary counts currently live processes and total_cpu_ms includes completed work. Queries can replay any virtual instant without polling, timers or worker processes.

## P1 offline guest integration

Use the test-only context manager with an already prepared AppSBX stub plan. Its application must explicitly read the test file. There is no automatic attachment to normal launches.

```python
import json
from pathlib import Path
from appsbx.guest_fixture import guest_snapshot
from appsbx.runtime import execute

config = json.loads(Path("fixtures/timed-system.json").read_text())
with guest_snapshot(plan, config, at_ms=2000) as test_plan:
    status = execute(test_plan)
```

The controller validates the schedule and streams JSON Lines to a temporary file inside an owner-only directory. The cloned plan supplies that file at `/run/appsbx/test-system.jsonl` through a read-only bind. The original plan is unchanged. The controller deletes the staging directory when the context closes, including on exceptions. Keep the context open through guest completion. No worker polls or updates the file. Choose another virtual instant on the next launch. Real networking, duplicate snapshot attachment and plans without network isolation are rejected.

The test profile is deliberately separate from the kernel and the runtime hardware configuration. The consistency requirements apply to the supplied fixture. The test data does not change ps, procfs, cgroup limits, the real clock or device access. Do not store secrets in test profiles.

### Validation and cost

`python3 -m unittest discover -s tests -p test_guest_fixture.py -v` launches two offline jq readers with different profiles and checks resource sums, service states and instance-specific data. A shell verifies write rejection, ordinary process visibility, and absence of the file on the unmodified plan. The negative tests also cover cleanup after an exception.

Run `python3 scripts/measure-guest-fixture.py` to repeat the [launch comparison](performance/guest-fixture.jsonl). One 20-logical-CPU runtime profile and the small timed fixture were used throughout. After a warmup pair, 20 pairs ran in alternating order. The prebuilt /bin/true command isolates attachment and launch cost from parsing by an application. Median time through exit and cleanup was 71.75 ms without the snapshot and 77.35 ms with it. The median of within-pair differences was +3.03 ms, with a range from −1.24 to +21.12 ms. Median fixture preparation took 0.73 ms. The proposed 20 ms goal was met at the median only.

A separate traced preparation peaked at 16,112 bytes of incremental Python allocations. Controller CPU during a two-second sleep with the snapshot attached was approximately 0.0035% of one core. These measurements exclude guest parsing, kernel memory, page cache and Python startup. The 5 MiB total per-instance memory target remains unverified. Large inventories require proportional file space and serialization time. No per-entry OS processes are launched.
