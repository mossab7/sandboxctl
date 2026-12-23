# Fixed-profile launch costs

23 December 2026. Run `python3 scripts/measure-startup.py --mounts --repeats 32`. One offline eight-CPU plan, one guest readiness probe, four shuffled conditions per round. All conditions include an empty destination under /run/appsbx. Extra sources were created before timing. Round zero is warmup. Paired deltas use the baseline in the same round, then take the median.

|Extra setup|Median ready ms|Median paired delta ms|
|---|---:|---:|
|None|38.61|0|
|48 empty directories|39.98|1.83|
|One read-only tree of 72 files|38.96|0.93|
|72 read-only file mounts|90.58|50.17|

The file count matches the increase in CPU files from eight to 32 logical CPUs. This isolates added mount cost on the current host. It cannot reconstruct unrecorded historical profiles. The directory case makes the destination read-only and requires a separate evaluation including staging and cleanup. No existing mount or protection was removed in this experiment.
