# Opt-in process queries for AppSBX tests

22 December 2026

Use the Python API for repeated queries and the JSON Lines adapter for a guest that reads an explicit snapshot. Both return labeled synthetic data. Neither changes the process table. No query code runs during an ordinary sandbox launch.

## Integration review

|Layer|Coverage|Compatibility and limitations|
|---|---|---|
|Application userspace|Python 3.10+ API and CLI support exact ID lookup, enumeration, name, owner, direct parent and counts.|Applications must opt in. The module uses the standard library and a virtual clock. It does not supply numeric kernel PIDs.|
|Filesystem|The controlled guest read an application-supplied, read-only JSON Lines file with the jq 1.6 module. Readers can filter and count rows.|Each file represents one instant. The reader scans the input. No extra mount, filesystem daemon or change to procfs is required.|
|Kernel process interfaces|The existing diagnostic exercised ps, procfs, thread listings and a signal-zero check on a real child.|Kernel task operations require real tasks. No interception or emulation of signals, waits, scheduling, tracing or process handles is provided. A fixture ID is never resolved against host PIDs.|
|Unmodified applications|Existing AppSBX behavior continues. The guest shell test confirmed that fixture group names did not appear in ps or numeric procfs command names.|Applications expecting OS-wide virtual processes cannot use this model transparently.|

## Using the query API

```python
from appsbx.system_fixture import EXAMPLE, SystemFixture

fixture = SystemFixture(EXAMPLE)
view = fixture.processes(1500)
assert view.get("worker:2")["cpu_ms"] == 250
assert view.count(parent="queue:0", owner="tester") == 4
for row in view.select(name="worker"):
    print(row["id"], row["rss_mib"])
assert fixture.processes(499).get("worker:2") is None
```

The original `Inventory` supports the same view through `inventory.query(at_ms)`. String IDs use a group name and a zero-based index. Invalid IDs raise ValueError. Well-formed missing or future IDs return None. Parent queries return direct children only. Filters combine by exact conjunction. Each row is a fresh dictionary. The Python count returns an integer. CLI records and jq count objects include a synthetic label.

```sh
python3 -m appsbx.system_fixture --at-ms 1500 --get worker:2
python3 -m appsbx.system_fixture --count --parent queue:0
python3 -m appsbx.system_fixture --processes --owner tester --name worker
```

Use --stdin for a custom [system configuration](SYSTEM-FIXTURE.md). A missing --get returns status 1 without output. Invalid input returns status 2. A valid empty selection succeeds.

## Guest file adapter

For a trusted test application, supply a generated snapshot and [the module](../fixtures/appsbx_query.jq) as read-only application files. The following commands demonstrate the same reader in the checkout.

```sh
python3 -m appsbx.system_fixture --at-ms 1500 > snapshot.jsonl
jq -n -L fixtures 'include "appsbx_query"; fixture_processes({id:"worker:2"})' snapshot.jsonl
jq -n -L fixtures 'include "appsbx_query"; fixture_count({parent:"queue:0"})' snapshot.jsonl
```

Use one query per stream. The adapter requires labeled generator output, skips system and service rows and accepts only string filters for id, name, owner and parent. It is a reader for trusted test data, not an authenticity check. It does not validate the entire snapshot or reject malformed ID strings as the Python API does. The default guest does not need jq. The integration test explicitly supplies the executable, its dependency closure, the module and the snapshot.

## Validation and performance

Run `python3 -m unittest discover -s tests -p test_process_query.py -v` and `python3 -m appsbx.diagnostic --processes --isolation`. The guest test requires /usr/bin/jq, Bubblewrap and working user namespaces. It passed child and owner filtering, missing-name counting and a per-ID CPU check. The separate isolation diagnostic passed real task membership, thread, parentage, host control exclusion and private-home checks. See [observed process listings](PROCESS-ENVIRONMENT.md).

Median microseconds per Python operation on this host, five batches of 20,000 calls using two groups. The timing excludes model construction and output formatting.

|Synthetic task count|Last ID lookup|Count by name|Count by parent|
|---:|---:|---:|---:|
|100|3.47|2.17|3.48|
|100,000|3.63|2.25|3.48|

The group index gives average constant-time ID and named-group access. A parent-only count scans groups and uses range lengths, without generating child rows. Iteration costs scale with groups visited and rows returned. A separate two-group, 100,000-task test peaked near 2.5 KiB of incremental traced Python allocations during construction, lookup and parent count. This excludes the input, imports and interpreter RSS.

A host-side jq count on 10,000 tasks took a median 237 ms over five runs including jq startup and a 1,809,260-byte input scan. This excludes snapshot generation and sandbox startup. Prefer the in-memory API for repeated lookups. File queries trade latency for a language-independent data format. No simulated task consumes an OS process.
