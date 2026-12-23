"""Rebuild the two qualification tables after verifying the trial records."""
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent


def read(name):
    return [json.loads(row) for row in (ROOT / name).read_text().splitlines()]


def scale():
    samples = read("scale.jsonl")
    runs = {(row["trial"], row["rows"]): row for row in samples}
    sizes = (0, 4, 1000, 10000, 100000)
    if len(samples) != 25 or set(runs) != {(i, n) for i in range(5) for n in sizes}:
        raise ValueError("expected five complete fixture rounds")
    for n in sizes:
        values = [median(runs[i,n][key] for i in range(5))
                  for key in ("bytes", "setup_ms", "peak_mib")]
        values += [median(runs[i,n][key] - runs[i,0][key] for i in range(5))
                   for key in ("elapsed_ms", "peak_mib")]
        print(f"|{n}|{values[0]}|" + "|".join(f"{v:.3f}" for v in values[1:]) + "|")


def egl():
    ratios = []
    hashes = set()
    for i in range(1, 5):
        rates = []
        for backend in ("native", "namespace"):
            name = f"{i}-{backend}.jsonl"
            meta, *groups, result = read(name)
            if (meta["backend"] != backend or not meta["graphics"] or meta["seconds"] != 15
                    or meta["grouped_cpu"] != (backend == "namespace")
                    or [g["phase"] for g in groups] != ["cold", "warm", "sustained"]
                    or any(g["width"] != 2 or len(g["rows"]) != 2 for g in groups)
                    or result != {"verified": True}):
                raise ValueError(name)
            hashes.add(meta["sha256"])
            rates.append(median(row["steady_rate"] for row in groups[-1]["rows"]))
        ratios.append(rates[1] / rates[0])
        print(f"|{i}|{rates[0]:.1f}|{rates[1]:.1f}|{ratios[-1]:.1%}|")
    if len(hashes) != 1:
        raise ValueError("mismatched binaries")
    print(f"Median paired ratio {median(ratios):.1%}")


if __name__ == "__main__":
    scale()
    egl()
