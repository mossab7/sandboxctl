"""One query shape, with explicit provenance. Only kernel tasks have PIDs."""
import json
import os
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


def _namespace_ids(root):
    status = (root / "status").read_text(errors="replace")
    return next(line.split()[1:] for line in status.splitlines() if line.startswith("NSpid:"))


def _children(root):
    for task in (root / "task").iterdir():
        yield from map(int, (task / "children").read_text().split())


def running_init(root):
    """Find a running sandbox's first process from its host-side controller.

    Needs nothing inside the sandbox, so any running sandbox can be viewed.
    """
    wanted = os.fsencode(root)
    pending = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            args = (path / "cmdline").read_bytes().split(b"\0")
            if (b"--identity-dir" in args and args[args.index(b"--identity-dir") + 1] == wanted
                    and path.stat().st_uid == os.getuid()):
                pending.append(int(path.name))
        except (OSError, IndexError):
            continue
    seen = set()
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            ids = _namespace_ids(Path(f"/proc/{pid}"))
            if len(ids) > 1:
                row = sample(pid)
                if row and ids[1] == "1":
                    return pid, row["start"]
                continue
            pending.extend(_children(Path(f"/proc/{pid}")))
        except (OSError, StopIteration):
            continue
    return None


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
            ids = _namespace_ids(root)
            if len(ids) < 2:
                continue
            yield row, int(ids[1])
            pending.extend(_children(root))
        except (OSError, StopIteration):
            continue


def live(root):
    try:
        registry = json.loads((root / LIVE).read_text())
    except FileNotFoundError:
        # No Host Services at launch: there are only ordinary tasks to show.
        init = running_init(root)
        if init is None:
            return []
        registry = dict(root=init, children={}, host=[])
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
