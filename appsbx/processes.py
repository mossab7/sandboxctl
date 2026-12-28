"""One query shape, with explicit provenance. Only kernel tasks have PIDs."""
import json
from pathlib import Path
from .services import LIVE, sample


def query(*providers):
    for provider in providers:
        yield from provider.rows()


class Synthetic:
    def __init__(self, inventory, at_ms):
        self.inventory, self.at_ms = inventory, at_ms

    def rows(self):
        for row in self.inventory.query(self.at_ms).select():
            yield dict(row, source="simulated", rss_kib=row["rss_mib"] * 1024)


class _SnapshotProvider:
    source: str

    def __init__(self, tasks):
        self.tasks = tasks

    def rows(self):
        for row in self.tasks:
            if row["source"] == self.source:
                yield row


class Native(_SnapshotProvider):
    source = "native"


class Placeholder(_SnapshotProvider):
    source = "placeholder"


class Host(_SnapshotProvider):
    source = "host"


def descendants(pid):
    # Follow the registered guest supervisor, never enumerate unrelated host rows.
    pending = [pid]
    seen = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        row = sample(current)
        if not row:
            continue
        try:
            root = Path(f"/proc/{current}")
            status = (root / "status").read_text(errors="replace")
            ids = next(line.split()[1:] for line in status.splitlines() if line.startswith("NSpid:"))
            if len(ids) < 2:
                continue
            yield row, int(ids[1])
            for task in (root / "task").iterdir():
                pending.extend(map(int, (task / "children").read_text().split()))
        except (OSError, StopIteration):
            continue


def live(root):
    try:
        registry = json.loads((root / LIVE).read_text())
    except FileNotFoundError:
        return []
    pid, start = registry["root"]
    tasks = []
    for row, guest in descendants(pid):
        if row["pid"] == pid and row["start"] != start:
            return []
        identity = str(row["pid"]) + ":" + str(row["start"])
        row["source"] = "placeholder" if identity in registry["children"] else "native"
        row["pid"] = guest
        row.pop("parent")
        row.pop("start")
        tasks.append(row)
    check = sample(pid)
    if not check or check["start"] != start:
        return []
    return list(query(Native(tasks), Placeholder(tasks), Host(registry["host"])))
