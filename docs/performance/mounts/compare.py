"""Check pairing and print median launch times for the CPU staging comparison."""
import json
from pathlib import Path
from statistics import median, quantiles

rows = [json.loads(line) for line in Path(__file__).with_name("cpu.jsonl").read_text().splitlines()]
for cores in (8, 12, 16, 20, 32):
    pairs = {}
    for row in rows:
        if row["cores"] != cores or not row["iteration"]:
            continue
        key = (row["iteration"], row["grouped"])
        if key in pairs or row["binds"] != (48 if key[1] else 50 + 3 * cores):
            raise ValueError("duplicate row or unexpected mount count")
        pairs[key] = row
    if set(pairs) != {(n, grouped) for n in range(1, 25) for grouped in (False, True)}:
        raise ValueError("missing comparison")

    def values(grouped, field):
        return [pairs[n, grouped][field] for n in range(1, 25)]

    direct, grouped = (values(flag, "inclusive_ready_ms") for flag in (False, True))
    totals = zip(values(False, "total_ms"), values(True, "total_ms"))
    metrics = [median(direct), median(grouped), median(values(True, "setup_ms")),
               quantiles(direct, n=10, method="inclusive")[8],
               quantiles(grouped, n=10, method="inclusive")[8],
               median(a - b for a, b in totals)]
    print(f"|{cores}|" + "|".join(f"{v:.2f}" for v in metrics) + "|")
