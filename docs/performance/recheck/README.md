# Startup and two-instance EGL recheck

23 December 2026. The runtime and isolation policy remained unchanged.

## Where startup time goes

The optional split probe writes one byte on entry to main. Host monotonic time starts before Popen and readiness ends when the parent receives the byte. It includes scheduling and pipe delivery. Tail includes application exit, launcher cleanup and Python wait polling. Preparation is excluded. Each column reports independent medians except the inclusive 90th percentile. We discarded round zero and used 24 shuffled rounds per profile.

|Logical CPUs|Ready ms|Tail ms|Total ms|Ready p90 ms|
|---:|---:|---:|---:|---:|
|8|36.98|1.22|38.13|54.76|
|12|44.48|1.21|45.65|56.32|
|16|53.65|1.25|54.82|76.80|
|20|61.45|1.21|62.60|89.79|
|32|89.57|1.18|90.73|133.67|

Most variation occurs before readiness. The number of read-only binds also rises from 74 to 146. These profiles vary together with mount count, so attribution to specific mounts requires a controlled comparison. The original 42 and 158 ms observations still lack profile records. Raw child rusage fields only reflect CPU charged to reaped children and can miss work across launcher boundaries. Use the lifecycle scope meter for CPU comparisons.

## Two concurrent EGL jobs

Each pair compares identical binaries on the selected render node using five-second sustained phases. The order alternated, starting native first. Rates are per-job median verified frames per second.

|Pair|Native|AppSBX|Ratio|
|---:|---:|---:|---:|
|1|2918.4|2937.2|100.6%|
|2|2411.5|3273.4|135.7%|
|3|3051.6|2822.9|92.5%|
|4|2532.4|2854.6|112.7%|

Median paired ratio was 106.7%. One pair missed 95%. The shared host had no reserved GPU or fixed clock. The spread precludes claiming a speedup or consistent compliance. Repeat under controlled load before changing the graphics backend. This offscreen test does not qualify desktop GLX.

## Reproduction

Run from the project root in Bash with a fresh output directory. Copy report.py there to summarize a fresh run.

```bash
set -e
out=$(mktemp -d)
cp docs/performance/recheck/report.py "$out/"
for i in 1 2 3 4; do
    order="native namespace"
    if (( i % 2 == 0 )); then order="namespace native"; fi
    for backend in $order; do
        python3 scripts/benchmark-runtime.py "$backend" "$out/$i-$backend.jsonl" --seconds 5 --widths 2 --render /dev/dri/renderD128
    done
done
python3 scripts/measure-startup.py --split --repeats 24 > "$out/startup.jsonl"
python3 "$out/report.py"
```
