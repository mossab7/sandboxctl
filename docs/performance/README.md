# AppSBX runtime preparation

December 21, 2026. One profiled pass per configuration on this host. Seconds include cProfile overhead. MiB count allocated blocks once per inode, including the object store and both temporary profiles. The first and second builds use separate state for the same copy of /bin/true. A repeat lookup of the second bundle took about 1–2 ms. These are preparation times, excluding process execution.

|Mode|First before → final (s)|Second before → final (s)|Two bundles before → final (MiB)|
|---|---|---|---|
|Headless|0.462 → 0.251|0.336 → 0.066|17.98 → 6.96|
|EGL|0.929 → 0.592|1.067 → 0.197|425.09 → 205.29|
|Desktop|4.293 → 2.722|4.625 → 1.355|772.15 → 337.55|

Run from the AppSBX root with the desktop runtime and Mesa installed.

```sh
for mode in none egl host; do
    python3 scripts/profile-runtime.py --mode "$mode" --shared
done
python3 -m appsbx.diagnostic --graphics gles
```

The JSONL files record the original profile, library sharing trial, intermediate build and final pass. The intermediate desktop build took 4.843 s on first use. A single directory walk reduced repeated resource traversal. Omit --shared to disable sharing on the current implementation. This alone cannot reconstruct the original traversal.

New CLI bundles share private read-only copies of eligible system dependencies through hard links. The cache never links directly to the original package. The system compiler build of the guard is serialized and copied separately into each bundle. Generated configuration and writable state stay private. Existing bundles remain unchanged. The controller account and installed packages are trusted. Old objects can accumulate after package upgrades. There is no automatic eviction.

The separate lifecycle campaign used a fixed workload and a single render node. At one instance AppSBX measured 42 ms warm headless and 104 ms warm EGL launch after preparation. At eight, median warm launches took 120 and 189 ms. Synchronous EGL readback reached 1200.5 frames/s alone and 994.8 per job at eight. These measurements do not establish desktop GLX or game compatibility. GLES 3 is an optional diagnostic. No display or device permission was broadened.

## December 22 standalone campaign

Run from the AppSBX root with a C compiler, a user systemd manager, cgroup v2 CPU and memory accounting, and the EGL/GBM development dependencies for graphics. The optional native mode runs the trusted benchmark directly. Each command requires a new output filename.

```sh
python3 scripts/benchmark-runtime.py namespace headless.jsonl
python3 scripts/benchmark-runtime.py namespace graphics.jsonl --render /dev/dri/renderD128
python3 scripts/benchmark-runtime.py native native.jsonl
```

The [headless](namespace-headless.jsonl) and [graphics](namespace-graphics.jsonl) runs each completed 12 batches. Cold creates fresh state without flushing host caches. Warm launches a new process in reused state. Sustained adds six seconds of overlapping work. Each run verifies private state ownership, application write rejection and checksums. Graphics checks readback on each frame. Readiness excludes sequential preparation. Rates below are per-job medians. CPU units are 120 million iteration loops per second.

|Jobs|Headless cold / warm ms|EGL cold / warm ms|CPU units/s|EGL frames/s|
|---:|---:|---:|---:|---:|
|1|70 / 158|130 / 178|3.15|1368|
|2|291 / 387|116 / 266|3.13|3440|
|4|254 / 487|156 / 414|3.18|2189|
|8|221 / 662|349 / 726|2.73|1077|

Warm startup was slower than in the previous campaign. A separate alternating launch test of /bin/true with prebuilt bundles measured medians of 46.51 ms without the two process utilities and 45.04 ms with them over 24 launches apiece. That comparison did not explain the difference between campaigns. No causal attribution or new native performance ratio is justified. These short runs provide no long-session capacity guarantee.

## Profile-controlled startup investigation

The earlier campaigns generated random profiles and did not record their CPU counts. Replaying 12 shuffled rounds per catalog width after one warmup with the same /bin/true payload yielded median total launch-to-exit times of 53.10, 53.89, 64.26, 85.42 and 107.62 ms for 8, 12, 16, 20 and 32 logical CPUs respectively. The corresponding read-only bind counts were 74, 86, 98, 110 and 146. This is evidence of a variable setup cost. It does not isolate the effect of every mount or establish why two historical single launches differed by 116 ms. The short command includes teardown, unlike time to WORK_READY. Run `python3 scripts/measure-startup.py` for the [matrix](startup-matrix.jsonl).

The [fixed-profile run](fixed/README.md) uses matching binaries per workload and fixes the namespace benchmark to an eight-CPU catalog item. Reproduce with the commands above, repeating both graphics and headless for native, then use `python3 docs/performance/fixed/report.py` with the four JSONL files in its directory. The new workload also times verified file I/O. The [independent gVisor comparison](gvisor/README.md) uses earlier matched binaries and a different measurement window.
