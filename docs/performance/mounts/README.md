# Fixed-profile launch costs

23 December 2026. Run `python3 scripts/measure-startup.py --mounts --repeats 32`. One offline eight-CPU plan, one guest readiness probe, four shuffled conditions per round. All conditions include an empty destination under /run/appsbx. Extra sources were created before timing. Round zero is warmup. Paired deltas use the baseline in the same round, then take the median.

|Extra setup|Median ready ms|Median paired delta ms|
|---|---:|---:|
|None|38.61|0|
|48 empty directories|39.98|1.83|
|One read-only tree of 72 files|38.96|0.93|
|72 read-only file mounts|90.58|50.17|

The file count matches the increase in CPU files from eight to 32 logical CPUs. This isolates added mount cost on the current host. It cannot reconstruct unrecorded historical profiles. The directory case makes the destination read-only and requires a separate evaluation including staging and cleanup. No existing mount or protection was removed in this experiment.

## Offline CPU staging

The offline executor now builds a fresh mode-0700 directory in /tmp for each launch. Only the three CPU range files and the three approved values per logical CPU are copied. The source walk rejects symlinks and nonregular inputs. Each file is bounded at 4096 bytes. Bubblewrap mounts the resulting directory read-only. It now rejects creating additional files inside the CPU subtree. Other sysfs paths and kernel process reporting are unchanged. The privileged real-network path still uses individual file mounts.

Normal cleanup removes the directory on return or exception. A controller killed with SIGKILL can leave a private temporary directory until host cleanup. The controller account remains trusted. The files are snapshots for the duration of a launch. There is no background service. Dry runs and callers executing raw plan arguments directly retain individual file mounts. The lifecycle runner uses the grouped path and reports the tree in disk usage and staging in preparation time.

### Paired results

Run `python3 scripts/measure-startup.py --compare-cpu --repeats 24` for the [samples](cpu.jsonl). Run `python3 docs/performance/mounts/compare.py` to validate the saved pairs and reproduce the table. Each shuffled round tests both paths in random order on the same plan. Exclude round zero. All times are milliseconds. Readiness includes staging. Total savings are median within-pair differences through cleanup. Both paths exclude initial bundle creation and persistent identity setup.

|CPUs|Direct median ready|Grouped median ready|Median staging|Direct p90|Grouped p90|Total saved|
|---:|---:|---:|---:|---:|---:|---:|
|8|53.40|44.16|8.84|106.55|79.69|8.63|
|12|68.20|45.90|10.56|121.28|95.39|15.68|
|16|75.59|45.29|12.54|144.32|77.84|21.15|
|20|82.51|44.28|13.60|136.73|54.28|31.98|
|32|140.17|55.53|25.53|183.81|92.29|70.18|

All profiles improved within this run. Load varied on this shared host. Compare within pairs, especially for the smaller profiles. This measures a minimal guest, and the paired result cannot predict desktop application launch time.

### Compatibility checks

- Two concurrent hardware EGL guests completed cold, warm and two-second sustained phases in the [smoke test](egl.jsonl). Their two temporary trees occupied 0.344 MiB combined. No throughput qualification is inferred from this short run.
- [Fixture checks](fixture.jsonl) from `python3 scripts/measure-guest-fixture.py` used one 20-CPU profile. Across 21 pairs, enabling the explicit fixture added a median 1.49 ms and a maximum 8.58 ms through exit. The trace covers fixture allocations only.
- Run `python3 -m unittest discover -s tests -p test_isolation_boundaries.py` for byte equivalence, separate directories, cleanup, rejected symlinks, changed arguments and an in-guest read and write-denial check.
