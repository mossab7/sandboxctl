"""Explicit synthetic workload fixtures. No runtime or process discovery hooks."""
import argparse
from bisect import bisect_right
from dataclasses import dataclass
import json
import re
import sys

MAX_ROWS = 100_000
MAX_INPUT = 1 << 20
EXAMPLE = {
    "cores": 2, "memory_mib": 512,
    "groups": [
        {"name": "test-root", "owner": "controller", "rss_mib": 8},
        {"name": "queue", "parent": "test-root", "rss_mib": 16, "cpu_ms_per_s": 25},
        {"name": "worker", "parent": "queue", "count": 4, "threads": 2,
         "start_ms": 500, "rss_mib": 32, "cpu_ms_per_s": 250},
    ],
}


def number(value, label, minimum=0, maximum=2**31 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer from {minimum} to {maximum}")
    return value


def token(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value):
        raise ValueError(f"invalid {label}")
    return value


@dataclass(frozen=True, slots=True)
class Usage:
    at_ms: int
    threads: int
    rss_mib: int
    cpu_ms_per_s: int
    accrued: int

    def units(self, now):
        return self.accrued + (now - self.at_ms) * self.cpu_ms_per_s


@dataclass(frozen=True, slots=True)
class Group:
    name: str
    parent: str | None
    count: int
    owner: str
    start_ms: int
    end_ms: int | None
    parent_count: int
    timeline: tuple[Usage, ...]

    def active(self, now):
        return self.start_ms <= now and (self.end_ms is None or now < self.end_ms)

    def usage(self, now):
        if len(self.timeline) == 1:
            return self.timeline[0]
        return self.timeline[bisect_right(self.timeline, now, key=lambda u: u.at_ms) - 1]


def _timeline(raw, start, end):
    changes = raw.get("changes", [])
    if not isinstance(changes, list):
        raise ValueError("expected a list of changes")
    previous = Usage(start, 1, 1, 0, 0)
    for index, event in enumerate((raw, *changes)):
        when = start
        if index:
            if (not isinstance(event, dict) or len(event) < 2 or
                    set(event) - {"at_ms", "rss_mib", "threads", "cpu_ms_per_s"}):
                raise ValueError("invalid usage change")
            when = number(event.get("at_ms"), "at_ms", previous.at_ms + 1)
            if end is not None and when >= end:
                raise ValueError("change outside lifetime")
        threads = number(event.get("threads", previous.threads), "threads", 1, 65535)
        rate = number(event.get("cpu_ms_per_s", previous.cpu_ms_per_s), "cpu_ms_per_s", 0, threads * 1000)
        rss = number(event.get("rss_mib", previous.rss_mib), "rss_mib")
        previous = Usage(when, threads, rss, rate, previous.units(when))
        yield previous


def _check_budgets(groups, cores, memory):
    # Net simultaneous exits and starts before checking each instant.
    events = {}
    for group in groups:
        rss = rate = 0
        for point in group.timeline:
            delta = events.setdefault(point.at_ms, [0, 0])
            delta[0] += group.count * (point.rss_mib - rss)
            delta[1] += group.count * (point.cpu_ms_per_s - rate)
            rss, rate = point.rss_mib, point.cpu_ms_per_s
        if group.end_ms is not None:
            delta = events.setdefault(group.end_ms, [0, 0])
            delta[0] -= group.count * rss
            delta[1] -= group.count * rate
    rss = rate = 0
    for when in sorted(events):
        rss += events[when][0]
        rate += events[when][1]
        if rss > memory or rate > cores * 1000:
            raise ValueError(f"resource budget exceeded at {when} ms")


class Inventory:
    """Immutable group records, expanded one synthetic row at a time."""

    def __init__(self, config):
        if not isinstance(config, dict) or set(config) != {"cores", "memory_mib", "groups"}:
            raise ValueError("expected cores, memory_mib and groups")
        self.cores = number(config["cores"], "cores", 1, 4096)
        self.memory_mib = number(config["memory_mib"], "memory_mib", 1)
        groups = config["groups"]
        if not isinstance(groups, list) or not groups:
            raise ValueError("expected a nonempty list of groups")
        by_name = {}
        rows = 0
        allowed = {"name", "parent", "count", "owner", "threads", "start_ms",
                   "rss_mib", "cpu_ms_per_s", "end_ms", "changes"}
        for raw in groups:
            if not isinstance(raw, dict) or not set(raw) <= allowed:
                raise ValueError("invalid group or unknown field")
            name = token(raw.get("name"), "group name")
            if name in by_name:
                raise ValueError("duplicate group name")
            count = number(raw.get("count", 1), "count", 1, MAX_ROWS)
            parent = raw.get("parent")
            start = number(raw.get("start_ms", 0), "start_ms")
            if not by_name:
                if parent is not None or count != 1 or start:
                    raise ValueError("first group must be one root starting at zero")
                parent_count = 0
            else:
                ancestor = by_name.get(token(parent, "parent"))
                if ancestor is None or start < ancestor.start_ms:
                    raise ValueError("parent must be declared earlier and start no later")
                parent_count = ancestor.count
            end = raw.get("end_ms")
            if end is not None:
                number(end, "end_ms", start + 1)
            if not by_name and end is not None:
                raise ValueError("root must remain active")
            if parent is not None and ancestor.end_ms is not None and (end is None or end > ancestor.end_ms):
                raise ValueError("child outlives parent")
            rows += count
            if rows > MAX_ROWS:
                raise ValueError("inventory exceeds row budget")
            by_name[name] = Group(name, parent, count, token(raw.get("owner", "tester"), "owner"),
                                  start, end, parent_count, tuple(_timeline(raw, start, end)))
        self.groups = tuple(by_name.values())
        _check_budgets(self.groups, self.cores, self.memory_mib)
        self._by_name = by_name

    def query(self, at_ms):
        return ProcessQuery(self, at_ms)

    def snapshot(self, at_ms):
        """Yield labeled records at a caller-supplied virtual time."""
        yield from self.query(at_ms).select()


@dataclass(frozen=True, slots=True)
class ProcessQuery:
    """Read-only queries at one virtual instant. IDs are fixture strings."""

    inventory: Inventory
    at_ms: int

    def __post_init__(self):
        number(self.at_ms, "at_ms")

    @staticmethod
    def _parse(reference):
        if not isinstance(reference, str):
            raise ValueError("expected a synthetic group:index ID")
        name, _, index = reference.partition(":")
        if not re.fullmatch(r"0|[1-9][0-9]{0,4}", index):
            raise ValueError("invalid synthetic index")
        return token(name, "group"), int(index)

    def _row(self, group, index):
        usage = group.usage(self.at_ms)
        age = self.at_ms - group.start_ms
        parent = (f"{group.parent}:{index % group.parent_count}"
                  if group.parent is not None else None)
        return {
            "synthetic": True, "id": f"{group.name}:{index}", "parent": parent,
            "name": group.name, "owner": group.owner, "threads": usage.threads,
            "start_ms": group.start_ms, "age_ms": age, "rss_mib": usage.rss_mib,
            "cpu_ms_per_s": usage.cpu_ms_per_s, "cpu_ms": usage.units(self.at_ms) // 1000,
        }

    def get(self, reference):
        name, index = self._parse(reference)
        group = self.inventory._by_name.get(name)
        if group is None or index >= group.count or not group.active(self.at_ms):
            return None
        return self._row(group, index)

    def _ranges(self, name, owner, parent):
        if owner is not None:
            token(owner, "owner")
        if parent is not None:
            parent_name, parent_index = self._parse(parent)
        groups = self.inventory.groups
        if name is not None:
            match = self.inventory._by_name.get(token(name, "name"))
            groups = (match,) if match else ()
        for group in groups:
            if not group.active(self.at_ms) or (owner is not None and owner != group.owner):
                continue
            if parent is None:
                yield group, range(group.count)
            elif group.parent == parent_name and parent_index < group.parent_count:
                yield group, range(parent_index, group.count, group.parent_count)

    def select(self, *, name=None, owner=None, parent=None):
        for group, indices in self._ranges(name, owner, parent):
            for index in indices:
                yield self._row(group, index)

    def count(self, *, name=None, owner=None, parent=None):
        return sum(len(indices) for _, indices in self._ranges(name, owner, parent))



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdin", action="store_true", help="read fixture JSON from standard input")
    parser.add_argument("--at-ms", type=int, default=1000, help="virtual time in milliseconds")
    args = parser.parse_args(argv)
    try:
        config = EXAMPLE
        if args.stdin:
            data = sys.stdin.buffer.read(MAX_INPUT + 1)
            if len(data) > MAX_INPUT:
                raise ValueError("fixture exceeds 1 MiB")
            config = json.loads(data.decode("utf-8"))
        for row in Inventory(config).snapshot(args.at_ms):
            print(json.dumps(row, separators=(",", ":")))
    except (ValueError, RecursionError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
