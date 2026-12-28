"""Unprivileged, disposable launch matrix, concurrent lifecycle and soak checks."""
import argparse
import contextlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import statistics
import subprocess
import sys
import tempfile
import time

bench = runpy.run_path(str(Path(__file__).with_name("benchmark-services.py")))
from appsbx.service_broker import launch
from appsbx.services import BOOT, LIVE, sample

BASE = bench["BASE"]
GUEST = """
import sys, hashlib, time
from pathlib import Path
if int(sys.argv[1]) & 2:
    sys.path.insert(0, '/run/appsbx-services')
    from service_client import requests
    assert next(requests()) == [dict(source='host',id='0',state='running')]
print("ready",flush=True)
t=time.monotonic()
for _ in range(32):
    hashlib.sha256(bytes(262144)).digest()
print(time.monotonic()-t,flush=True)
for line in sys.stdin:
    if int(sys.argv[1]) & 2:
        assert next(requests('stats 0'))['state']=='running'
    print("ok",flush=True)
"""


def config(mode):
    rules = {}
    if mode & 1:
        rules.update({f"system:test{i}": dict(bench["RULE"], task=f"test{i}") for i in range(10)})
    if mode & 2:
        pid = os.getpid()
        rules[f"proc:{BOOT}:{pid}:{sample(pid)['start']}"] = dict(bench["RULE"], mode="broker", fields=["state"])
    return rules


@contextlib.contextmanager
def workload(mode, crash=False, reuse=None):
    with (contextlib.nullcontext(reuse) if reuse else tempfile.TemporaryDirectory()) as d:
        root = Path(d)
        argv = BASE + ["/usr/bin/python3", "-c", GUEST, str(mode)]
        start = time.monotonic()
        manager = launch(root, config(mode), argv) if mode else contextlib.nullcontext(argv)
        with manager as args:
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    assert proc.stdout.readline() == b"ready\n"
                    ready = time.monotonic() - start
                    duration = float(proc.stdout.readline())
                    if mode:
                        folder = Path(args[args.index("/run/appsbx-services")-1])
                        reg = json.loads((root / LIVE).read_text())
                        assert len(reg["children"]) == (10 if mode & 1 else 0)
                    yield proc, (ready*1000, duration*1000)
                    if crash:
                        proc.kill()
                finally:
                    proc.stdin.close()
                    code = proc.wait(timeout=10)
                    assert (code != 0) == crash
        if mode:
            assert not folder.exists() and not (root / LIVE).exists()
            for key in reg["children"]:
                pid, ticks = map(int, key.split(":"))
                row = sample(pid)
                assert not row or row["start"] != ticks, row


def run(i):
    with workload(i % 4, bool(i // 4 % 2)) as (_, results):
        return results


def usage():
    pending = [os.getpid()]
    seen = set()
    out = dict(rss=0, pss=0, cpu_ms=0, fds=0, tasks=0)
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        root = Path(f"/proc/{pid}")
        try:
            rss, pss = bench["memory"](pid)
            out["fds"] += len(list((root/"fd").iterdir()))
            out["rss"] += rss
            out["pss"] += pss
            out["cpu_ms"] += sample(pid)["cpu_ms"]
            out["tasks"] += 1
            for task in (root/"task").iterdir():
                pending.extend(map(int, (task/"children").read_text().split()))
        except (OSError, ValueError):
            pass
    return out


def soak(seconds):
    with workload(3) as (proc, _):
        start = time.monotonic()
        queries = 0
        while True:
            elapsed = time.monotonic() - start
            if queries % 60 == 0 or elapsed >= seconds:
                print(round(elapsed, 2), queries, usage(), flush=True)
            if elapsed >= seconds:
                break
            proc.stdin.write(b"query\n")
            proc.stdin.flush()
            assert proc.stdout.readline() == b"ok\n"
            queries += 1
            time.sleep(.5)
    print("after", usage())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--soak", type=int)
    p.add_argument("--warm", action="store_true")
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--rounds", type=int, default=6)
    args = p.parse_args()
    if args.soak:
        soak(args.soak)
    elif args.warm:
        with tempfile.TemporaryDirectory() as directory:
            for mode in range(4):
                data = []
                for i in range(args.rounds+1):
                    with workload(mode, reuse=directory) as (_, result):
                        if i:
                            data.append(result)
                print(mode, "warm start / workload ms", *map(statistics.median, zip(*data)))
    else:
        with ThreadPoolExecutor(args.parallel) as pool:
            values = list(pool.map(run, range(args.rounds*4)))
        for mode in range(4):
            print(mode, "median start / workload ms", *map(statistics.median, zip(*values[mode::4])))
