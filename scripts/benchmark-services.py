"""Run in a fresh user scope. See docs/HOST-SERVICES.md."""
from contextlib import ExitStack
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appsbx.service_broker import launch
from appsbx.services import sample, LIVE, BOOT

CG = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::/")[1]
BASE = ["bwrap", "--die-with-parent", "--unshare-user", "--unshare-pid", "--unshare-net",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--"]
RULE = dict(mode="placeholder", name="test", task="test", fields=[])


def memory(pid):
    stats = Path(f"/proc/{pid}/smaps_rollup").read_text()
    return [int(line.split()[1]) for line in stats.splitlines() if line.startswith(("Rss:", "Pss:"))]


def kernel():
    return int(dict(line.split() for line in (CG / "memory.stat").read_text().splitlines())["kernel"]) // 1024


def placeholders(n):
    with tempfile.TemporaryDirectory() as root:
        policy = {f"system:test{i}": dict(RULE, task=f"test{i}") for i in range(n)}
        with launch(Path(root), policy, BASE + ["/usr/bin/cat"]) as args:
            before = kernel()
            start = time.perf_counter()
            with subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
                try:
                    while not (Path(root) / LIVE).exists():
                        if proc.poll() is not None or time.perf_counter() - start > 30:
                            raise RuntimeError("supervisor startup failed")
                        time.sleep(.001)
                    elapsed = time.perf_counter() - start
                    reg = json.loads((Path(root) / LIVE).read_text())
                    ids = [int(value.split(":")[0]) for value in reg["children"]]
                    assert len(ids) == n
                    time.sleep(.35)
                    delta = kernel() - before
                    rss = pss = 0
                    for pid in ids:
                        r, p = memory(pid)
                        rss += r
                        pss += p
                    def ticks():
                        return sum(sample(pid)["cpu_ms"] for pid in ids)
                    initial = ticks()
                    time.sleep(2)
                    cpu = ticks() - initial
                    timings = []
                    for _ in range(20):
                        t = time.perf_counter()
                        for pid in ids:
                            sample(pid)
                        timings.append((time.perf_counter() - t) * 1000)
                    print(dict(n=n, start_ms=elapsed*1000, rss=rss, pss=pss,
                               kernel_delta=delta, cpu_ms=cpu, scan_ms=statistics.median(timings)), flush=True)
                finally:
                    proc.stdin.close()
                assert proc.wait(timeout=5) == 0
                assert all(not sample(pid) for pid in ids)


def enumeration(n):
    """Measure full guest ps, including fork, exec, formatting and pipe I/O."""
    code = """
import time, statistics, subprocess
values = []
for _ in range(20):
    t = time.perf_counter()
    output = subprocess.check_output(["ps", "-eo", "pid=,comm="])
    values.append((time.perf_counter() - t)*1000)
    assert sum(row.split()[1].startswith(b"test") for row in output.splitlines()) == COUNT
print(dict(n=COUNT, guest_ps_ms=statistics.median(values)))
"""
    with tempfile.TemporaryDirectory() as root:
        policy = {f"system:test{i}": dict(RULE, task=f"test{i}") for i in range(n)}
        with launch(Path(root), policy, BASE + ["/usr/bin/python3", "-c", code.replace("COUNT", str(n))]) as args:
            subprocess.run(args, check=True, timeout=30)


GUEST = r"""
from concurrent.futures import ThreadPoolExecutor
import socket, sys, time, json
from pathlib import Path

folder = Path("/run/appsbx-services")
cmd = (folder / "key").read_bytes() + b" stats 0\n"
clients = []
for _ in range(int(sys.argv[1])):
    client = socket.socket(socket.AF_UNIX)
    client.settimeout(15)
    client.connect(str(folder / "socket"))
    stream = client.makefile("rb")
    client.sendall(cmd)
    assert b'"source":"host"' in stream.readline()
    clients.append((client, stream))
print("ready", flush=True)
input()

def measure(pair):
    client, stream = pair
    times = []
    for _ in range(1000):
        start = time.perf_counter()
        client.sendall(cmd)
        assert b'"source":"host"' in stream.readline()
        times.append(round((time.perf_counter() - start) * 1e6, 1))
    return times

start = time.monotonic()
with ThreadPoolExecutor(len(clients)) as pool:
    times = [value for batch in pool.map(measure, clients) for value in batch]
print(json.dumps([start, time.monotonic(), times]))
"""


def broker(profiles, connections):
    import os
    assert connections % profiles == 0
    pid = os.getpid()
    key = f"proc:{BOOT}:{pid}:{sample(pid)['start']}"
    policy = {key: dict(RULE, mode="broker", fields=["state", "threads", "rss_kib", "cpu_ms"])}
    before = memory(pid)
    with ExitStack() as stack:
        clients = []
        for _ in range(profiles):
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            args = stack.enter_context(launch(folder, policy, BASE + [
                "/usr/bin/python3", "-c", GUEST, str(connections // profiles)]))
            proc = stack.enter_context(subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            assert proc.stdout.readline() == b"ready\n"
            clients.append(proc)
        after = memory(pid)
        # Only direct children of this dedicated harness, excluding guest launchers.
        workers = set(map(int, Path(f"/proc/{pid}/task/{pid}/children").read_text().split()))
        workers.difference_update(p.pid for p in clients)
        worker_pss = sum(memory(worker)[1] for worker in workers)
        for proc in clients:
            proc.stdin.write(b"\n")
            proc.stdin.flush()
        results = [json.loads(proc.stdout.readline()) for proc in clients]
        for proc in clients:
            assert proc.wait(timeout=5) == 0
        times = sorted(t for _, _, batch in results for t in batch)
        elapsed = max(r[1] for r in results) - min(r[0] for r in results)
        print(dict(profiles=profiles, connections=connections, rps=len(times)/elapsed,
                   median_us=statistics.median(times), p95_us=times[int(len(times)*.95)],
                   rss_delta=after[0]-before[0], pss_delta=after[1]-before[1], worker_pss=worker_pss), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        broker(*map(int, sys.argv[1:]))
    else:
        for count in [0, 10, 100, 1000]:
            if sys.argv[1:] == ["--enumerate"]:
                enumeration(count)
            else:
                placeholders(count)
