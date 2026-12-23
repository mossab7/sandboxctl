# AppSBX qualification on 23 December 2026

## Opt-in snapshot scale

Run `python3 scripts/measure-fixture-scale.py`. Five shuffled rounds each use a fresh systemd user scope per sample with the same eight-CPU profile and a prebuilt offline bundle. The controller produces explicit JSON lines. A guest wc streams the entire snapshot, checking the number of lines against the process count plus one system and two service records. The disabled baseline reads /dev/null. This is a transfer and counting check. The smaller jq integration tests separately check accounting.

|Process rows|File bytes|Setup ms|Peak MiB|Added time ms|Added peak MiB|
|---:|---:|---:|---:|---:|---:|
|0|0|0.004|18.289|0.000|0.000|
|4|1378|1.025|18.270|2.644|0.098|
|1000|187533|11.373|18.523|15.004|0.289|
|10000|1879535|92.283|20.145|93.135|1.922|
|100000|18889534|991.035|36.750|1000.104|18.629|

Medians of five measurements. Added values are medians of differences from the disabled case in each round. Time spans snapshot setup through guest exit and snapshot cleanup. Peak includes controller, guest and charged filesystem cache. The 20 ms and 5 MiB targets held for the two smaller enabled sizes by median. At 10,000 rows setup alone exceeds the time budget. At the 100,000-row limit the complete JSONL file alone is about 18 MiB. The summary API avoids expansion when an explicit summary is sufficient. Full exports remain opt-in. No process runs per entry.

## Two-job hardware EGL

Four alternating pairs of two active jobs using the same compiled workload. Each sustained batch targeted 15 seconds. The private offline namespace used grouped CPU mounts. These are per-job median verified frames per second.

|Pair|Native|AppSBX|Relative|
|---|---:|---:|---:|
|1|2840.1|3049.5|107.4%|
|2|2846.6|2678.4|94.1%|
|3|3019.0|2675.8|88.6%|
|4|2620.0|2688.0|102.6%|

Median paired throughput reached 98.3%, but two trials missed 95%. The shared desktop GPU was neither reserved nor frequency locked. This does not establish a consistent pass. Hardware GLX on the host display separately failed at context creation (stage 12), including a diagnostic retry with explicit iris driver selection. The native desktop reported direct acceleration. No access to the primary card node was added.

### Reproduction

Run the following Bash commands from the repository root. The reporter also validates the checked-in samples if run directly with `python3 docs/performance/qualification/report.py`.

```bash
set -e
out=$(mktemp -d)
cp docs/performance/qualification/report.py "$out/"
python3 scripts/measure-fixture-scale.py >"$out/scale.jsonl"
for i in 1 2 3 4; do
    order="native namespace"
    if (( i % 2 == 0 )); then order="namespace native"; fi
    for backend in $order; do
        python3 scripts/benchmark-runtime.py "$backend" "$out/$i-$backend.jsonl" --seconds 15 --widths 2 --render /dev/dri/renderD128
    done
done
python3 "$out/report.py"
```
