"""Opt-in, deterministic system model for applications consuming test records."""
import argparse
from graphlib import TopologicalSorter
import json
import sys

from .process_fixture import EXAMPLE as WORKLOAD, MAX_INPUT, Inventory, number, token

EXAMPLE = {
    "system": {"name": "test-lab", "os": "linux-test", "release": "v1"},
    "hardware": {"cpu": "test-cpu", "cores": 2, "memory_mib": 512,
                 "disk_mib": 4096, "gpu": "test-display"},
    "disk_used_mib": 256,
    "groups": WORKLOAD["groups"],
    "services": {"dispatcher": "queue", "pool": "worker", "archive": None},
}


def fields(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("expected fields " + ", ".join(keys))
    return value


class SystemFixture:
    """Services reference groups. A null group represents a disabled service."""

    def __init__(self, config):
        fields(config, EXAMPLE)
        system = fields(config["system"], EXAMPLE["system"])
        self._system = {key: token(value, key) for key, value in system.items()}
        hw = fields(config["hardware"], EXAMPLE["hardware"])
        self._inventory = Inventory(dict(cores=hw["cores"], memory_mib=hw["memory_mib"],
                                         groups=config["groups"]))
        self._hardware = dict(cpu=token(hw["cpu"], "cpu"), gpu=token(hw["gpu"], "gpu"),
                              disk_mib=number(hw["disk_mib"], "disk_mib", 1),
                              cores=self._inventory.cores, memory_mib=self._inventory.memory_mib)
        self._used = number(config["disk_used_mib"], "disk_used_mib", 0, hw["disk_mib"])
        services = config["services"]
        if not isinstance(services, dict):
            raise ValueError("expected a service map")
        groups = {group.name: group for group in self._inventory.groups}
        self._services = {}
        self._requires = {}
        for name, target in services.items():
            deps = []
            if isinstance(target, dict):
                fields(target, ("group", "requires"))
                deps = target["requires"]
                target = target["group"]
                if not isinstance(deps, list) or target is None:
                    raise ValueError("expected enabled group and dependency list")
                if any(token(dep, "dependency") not in services for dep in deps) or len(set(deps)) != len(deps):
                    raise ValueError("unknown or repeated service dependency")
            self._requires[name] = tuple(deps)
            token(name, "service")
            if target is not None and token(target, "target") not in groups:
                raise ValueError("unknown service group")
            self._services[name] = groups.get(target)

        for name in TopologicalSorter(self._requires).static_order():
            group = self._services[name]
            for dependency in self._requires[name]:
                required = self._services[dependency]
                if (required is None or required.start_ms > group.start_ms or
                        (required.end_ms is not None and
                         (group.end_ms is None or group.end_ms > required.end_ms))):
                    raise ValueError("required service must cover the dependent lifetime")

    def processes(self, at_ms):
        """Return the opt-in fixture query interface for this instant."""
        return self._inventory.query(at_ms)

    def summary(self, at_ms):
        number(at_ms, "at_ms")
        count = threads = rss = rate = cpu_ms = 0
        exited_cpu_ms = 0
        for group in self._inventory.groups:
            if at_ms < group.start_ms:
                continue
            if not group.active(at_ms):
                exited_cpu_ms += group.count * (group.usage(group.end_ms).units(group.end_ms) // 1000)
                continue
            usage = group.usage(at_ms)
            count += group.count
            threads += group.count * usage.threads
            rss += group.count * usage.rss_mib
            rate += group.count * usage.cpu_ms_per_s
            cpu_ms += group.count * (usage.units(at_ms) // 1000)
        hw = self._hardware
        return dict(synthetic=True, kind="system", uptime_ms=at_ms,
                    system=self._system.copy(), hardware=hw.copy(),
                    resources=dict(processes=count, threads=threads, rss_mib=rss,
                                   free_mib=hw["memory_mib"] - rss, cpu_ms=cpu_ms,
                                   total_cpu_ms=cpu_ms + exited_cpu_ms,
                                   cpu_ms_per_s=rate, idle_ms_per_s=hw["cores"] * 1000 - rate,
                                   disk_used_mib=self._used, disk_free_mib=hw["disk_mib"] - self._used))

    def snapshot(self, at_ms):
        yield self.summary(at_ms)
        for name, group in self._services.items():
            active = group is not None and group.active(at_ms)
            state = ("disabled" if group is None else "running" if active else
                     "pending" if at_ms < group.start_ms else "stopped")
            yield dict(synthetic=True, kind="service", name=name,
                       state=state, requires=list(self._requires[name]),
                       group=group.name if group else None, instances=group.count if active else 0,
                       since_ms=group.start_ms if active else None)
        for row in self._inventory.snapshot(at_ms):
            row["kind"] = "process"
            yield row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdin", action="store_true", help="read JSON configuration from stdin")
    parser.add_argument("--at-ms", type=int, default=1500)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summary", action="store_true", help="skip service and process expansion")
    mode.add_argument("--processes", action="store_true", help="only synthetic process records")
    mode.add_argument("--count", action="store_true", help="count matching synthetic processes")
    mode.add_argument("--get", metavar="GROUP:INDEX", help="return one synthetic record or exit 1")
    for key in ("name", "owner", "parent"):
        parser.add_argument("--" + key, help="exact filter for --processes or --count")
    args = parser.parse_args(argv)
    try:
        config = EXAMPLE
        if args.stdin:
            data = sys.stdin.buffer.read(MAX_INPUT + 1)
            if len(data) > MAX_INPUT:
                raise ValueError("fixture exceeds 1 MiB")
            config = json.loads(data.decode("utf-8"))
        fixture = SystemFixture(config)
        filters = dict(name=args.name, owner=args.owner, parent=args.parent)
        if any(v is not None for v in filters.values()) and not (args.processes or args.count):
            parser.error("filters require --processes or --count")
        query = fixture.processes(args.at_ms)
        if args.get is not None:
            match = query.get(args.get)
            if match is None:
                return 1
            rows = [dict(match, kind="process")]
        elif args.count:
            rows = [dict(synthetic=True, kind="count", count=query.count(**filters))]
        elif args.processes:
            rows = (dict(row, kind="process") for row in query.select(**filters))
        else:
            rows = [fixture.summary(args.at_ms)] if args.summary else fixture.snapshot(args.at_ms)
        for row in rows:
            print(json.dumps(row, separators=(",", ":")))
    except (ValueError, RecursionError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
