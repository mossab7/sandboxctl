"""Validate and summarize the repeated, matched measurements in this folder."""
import json
from pathlib import Path
from statistics import median, quantiles

ROOT = Path(__file__).resolve().parent


def read(name):
    return [json.loads(line) for line in (ROOT / name).read_text().splitlines()]


def graphics():
    hashes = set()
    ratios = []
    for trial in range(1, 5):
        rates = []
        for backend in ("native", "namespace"):
            name = f"{trial}-{backend}.jsonl"
            meta, cold, warm, sustained, end = read(name)
            if (meta["backend"] != backend or not meta["graphics"] or meta["seconds"] != 5
                    or end != {"verified": True}):
                raise ValueError(name)
            hashes.add(meta["sha256"])
            for batch, phase in zip((cold, warm, sustained), ("cold", "warm", "sustained")):
                if batch["phase"] != phase or batch["width"] != 2 or len(batch["rows"]) != 2:
                    raise ValueError(name)
            rates.append(median(r["steady_rate"] for r in sustained["rows"]))
        ratios.append(rates[1] / rates[0])
        print(f"|{trial}|{rates[0]:.1f}|{rates[1]:.1f}|{ratios[-1]:.1%}|")
    if len(hashes) != 1:
        raise ValueError("workload mismatch")
    print(f"Median paired ratio {median(ratios):.1%}")


def startup():
    samples = read("startup.jsonl")
    for cores in sorted({r["cores"] for r in samples}):
        rows = [r for r in samples if r["cores"] == cores and r["iteration"]]
        if sorted(r["iteration"] for r in rows) != list(range(1, 25)):
            raise ValueError("incomplete startup rounds")
        metrics = [median(r[k] for r in rows) for k in
                   ("ready_ms", "tail_ms", "elapsed_ms")]
        metrics.append(quantiles([r["ready_ms"] for r in rows], n=10, method="inclusive")[8])
        print(f"|{cores}|" + "|".join(f"{x:.2f}" for x in metrics) + "|")


if __name__ == "__main__":
    graphics()
    startup()
