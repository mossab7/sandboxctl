# AppSBX process environment and simulator

22 December 2026

**A target using ordinary Linux process queries sees real processes in its PID namespace.** Generating a fixture does not create a kernel task, add a PID directory or modify a process listing. An application receives simulated rows only when its test code explicitly reads them. AppSBX does not mount or inject the fixture into guests.

## Target process observations

Run `python3 -m appsbx.diagnostic --processes` from the repository root. These observations are from a disposable headless guest in stub network mode, using the example profile. The target shell started one real sleep child. A separate host control remained alive during the checks.

|Query|Observed result|
|---|---|
|Plain `ps`|In this run without a controlling terminal, it showed Bubblewrap init, two entries named check, sleep and ps. Default selection can vary with user and terminal.|
|`ps aux` and `ps -ef`|Both showed PID 1, the target and its child. Neither showed the unique argument of the host control.|
|`ps -eww -o pid=,ppid=,comm=,args=`|The child and ps had the target as their parent. The host marker was absent.|
|`ps -eL -o pid=,lwp=,comm=`|The thread listing included the live guest processes and ps. Each listed task in this run had one thread.|
|Enumerating numeric directories in `/proc`|The shell found four live PIDs after ps had exited. The diagnostic checks membership against the other listings without requiring a fixed count.|
|Reading `/proc/self/status` and the child's status file|The shell's PID matched its own shell variable. The child PID and parent PID matched the shell's recorded relationship.|
|`kill -0` on the child|Succeeded while the child was alive. This tests a specific process and does not enumerate processes.|
|`top`, `pgrep`, `pidof`|Shell command lookup found none in this minimal bundle. A target that requires these commands must supply the tools. Their behavior was not tested.|

A snapshot can change between queries as processes start and exit. Applications using their own procfs readers are expected to see the same namespace membership subject to permissions. No third-party library was tested. Display services, application helpers and additional threads can change the result. The host control is a regression check for this guest configuration. It does not certify every possible information channel.

## Explicit simulation

Run the built-in example with `python3 -m appsbx.process_fixture --at-ms 1500`. For a custom workload, pass UTF-8 JSON on standard input.

```sh
python3 -m appsbx.process_fixture --stdin --at-ms 1500 <<'JSON'
{
  "cores": 2,
  "memory_mib": 512,
  "groups": [
    {"name": "test-root", "owner": "controller", "rss_mib": 8},
    {"name": "queue", "parent": "test-root", "rss_mib": 16, "cpu_ms_per_s": 25},
    {"name": "worker", "parent": "queue", "count": 4, "threads": 2,
     "start_ms": 500, "rss_mib": 32, "cpu_ms_per_s": 250}
  ]
}
JSON
```

The CLI streams one JSON object per line. Each includes `"synthetic":true` and a string identifier such as `worker:0`. These IDs have no meaning to kernel APIs. The example emits six rows at 1500 ms. Each worker has accumulated 250 ms of CPU time. Total simulated resident memory is 152 MiB.

For in-process tests, iterate over `Inventory(config).snapshot(at_ms)` from `appsbx.process_fixture`. Supply a dictionary and an integer virtual clock. The simulator never samples the host process table or wall clock. Replaying a snapshot is deterministic.

- The first group defines one root starting at zero. Each subsequent group names a prior parent group. Instances are assigned to parent instances round-robin. Children cannot start before parents.
- Counts, thread counts and RSS are per group definition, with RSS and threads applied to each instance. Defaults are one instance, one thread, 1 MiB RSS, owner tester, start time zero and idle CPU.
- Rows appear at their start time and persist until an optional exclusive end_ms. CPU milliseconds are elapsed milliseconds times the configured rate divided by 1000, rounded down. CPU rates cannot exceed thread or aggregate core capacity. Aggregate private RSS cannot exceed the memory budget. Shared pages, exits, scheduling and resource enforcement are outside this model.
- Input is limited to 1 MiB on the CLI and 100,000 simulated rows. Memory grows with group definitions when streaming. Collecting output into a list incurs storage per row.

## Regression and cost checks

Run `python3 -m unittest discover -s tests -p test_process_fixture.py` for fixture tests. The guest integration test is in `tests/test_diagnostic.py`. Only that separate guest diagnostic starts real test processes.

On this host, iterating a two-group fixture with 100,000 rows took approximately 100 ms of CPU per pass averaged over five passes. A separate tracemalloc run peaked at about 2.5 KiB of incremental traced allocations for construction and streamed counting after imports and input creation. This excludes interpreter startup, serialization, consumer storage and total process RSS. No background service runs.
