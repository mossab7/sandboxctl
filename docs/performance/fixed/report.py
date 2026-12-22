"""Render comparable profile-controlled measurements."""
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
print("""# Fixed-profile baseline

The namespace benchmark uses the first eight-logical-CPU catalog item. Each width has one batch per phase. Ready times exclude sequential preparation. Steady measurements are per-job medians from a separate six-second target launch. The I/O interval includes open, write of 4 MiB, fsync, immediate reread, verification and close. It is a warm-cache workload. Peak scope memory includes cache. CPU rates count 120 million integer iterations per unit and graphics rates count verified EGL frames. Percentages divide namespace by native throughput. Variation across these short runs limits conclusions.

|Mode|Jobs|Cold ms|Warm ms|Peak MiB|I/O ms|Native rate|AppSBX rate|Relative|
|---|---:|---:|---:|---:|---:|---:|---:|---:|""")
for mode in ("headless", "graphics"):
    runs = {}
    hashes = set()
    for backend in ("native", "namespace"):
        path = ROOT / f"{backend}-{mode}.jsonl"
        meta, *groups, end = map(json.loads, path.read_text().splitlines())
        if end != {"verified": True} or len(groups) != 12 or meta["seconds"] != 6:
            raise ValueError(path)
        hashes.add(meta["sha256"])
        runs[backend] = {(g["width"], g["phase"]):g["rows"] for g in groups}
    if len(hashes) != 1:
        raise ValueError("mismatched workloads")
    for n in (1, 2, 4, 8):
        def med(key, phase="sustained", backend="namespace"):
            return median(r[key] for r in runs[backend][n,phase])
        base = med("steady_rate", backend="native")
        rate = med("steady_rate")
        metrics = [med("ready_ms","cold"), med("ready_ms","warm"), med("peak_scope_mib"),
                   med("io_ms"), base, rate]
        print(f"|{mode}|{n}|" + "|".join(f"{v:.2f}" for v in metrics) + f"|{rate/base:.1%}|")
