# P2 runtime preparation and graphics

22 December 2026

## Executable hashing

Run `python3 scripts/measure-bundle-key.py`. This compares eight alternating trials per method on generated local files. Both hash the entire file on every lookup and compare the resulting bundle keys. The new path uses one reusable 256 KiB buffer for the app and VNC server. Memory figures are tracemalloc peaks for one additional call. See [key samples](keys.jsonl).

|Payload|Previous median|New median|Previous traced peak|New traced peak|
|---|---:|---:|---:|---:|
|1 MiB|4.07 ms|4.17 ms|1,053,114 B|267,377 B|
|64 MiB|257.10 ms|247.73 ms|67,113,402 B|267,377 B|

The main benefit is bounded memory. Small-file timing varied slightly. Content changes of the same length invalidate the cache. Library discovery now stops once it finds an approved candidate instead of scanning every directory in advance. Existing shared dependencies and private writable homes retain their previous ownership rules.

## Preparation checks

Run `python3 scripts/profile-runtime.py --shared --mode host` and repeat for egl and none. See [before](before.jsonl) and [after](after.jsonl). The first profiled desktop preparation took 6.36 s before and 3.68 s after. EGL took 1.55 s and 0.73 s respectively. These are single observations subject to cache state, CPU load and profiling overhead. They do not establish a causal launch-speed improvement. Two desktop bundles still occupy about 340 MiB combined.

## Graphics

The opt-in software GLX path passed the Mesa acceleration query for a software renderer and two pixel readbacks, both on fresh and cached private Xvfb CLI launches. Hardware EGL and GLES passed their separate render-node and pixel checks. Hardware GLX on the host display still failed at stage 12. The test did not add a primary device, switch drivers automatically or grant desktop access to private Xvfb. Software rendering does not satisfy an accelerated throughput target. See [usage](../../DIAGNOSTIC.md#private-software-glx).
