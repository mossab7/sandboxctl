"""Measure content key generation independently of app staging."""
import hashlib
import json
from pathlib import Path
import sys
import statistics
import tempfile
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appsbx.elf import _bundle_key


def original(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:20]


with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "payload"
    for size in (1, 64):
        with path.open("wb") as stream:
            for _ in range(size):
                stream.write(b"z" * 1048576)
        expected = original(path)
        samples = {original: [], _bundle_key: []}
        for i in range(8):
            for func in list(samples)[::1 if i % 2 else -1]:
                start = time.perf_counter()
                key = func(path)
                samples[func].append(1000 * (time.perf_counter() - start))
                if key != expected:
                    raise ValueError("digest mismatch")
        for func, times in samples.items():
            tracemalloc.start()
            func(path)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            print(json.dumps(dict(mib=size, method=func.__name__, median_ms=statistics.median(times),
                                  peak_traced_bytes=peak)))
