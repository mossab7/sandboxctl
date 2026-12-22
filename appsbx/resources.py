"""Controller-side policy for optional, verified cgroup v2 user scopes."""
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import sys


@dataclass(frozen=True)
class Limits:
    cpu_percent: int | None = None
    memory_mib: int | None = None
    tasks: int | None = None

    def __post_init__(self):
        for value, low, high in ((self.cpu_percent, 1, 25600),
                                 (self.memory_mib, 64, 1048576), (self.tasks, 8, 1048576)):
            if value is not None and (type(value) is not int or not low <= value <= high):
                raise ValueError(f"resource limit must be an integer in [{low}, {high}]")

    def enabled(self):
        return any(v is not None for v in asdict(self).values())

    def arguments(self):
        return [str(v or 0) for v in (self.cpu_percent, self.memory_mib, self.tasks)]

    def command(self, argv, net_inode=0):
        if not self.enabled():
            return argv
        args = ["/usr/bin/systemd-run", "--user", "--scope", "--quiet"]
        if self.cpu_percent:
            args.append(f"--property=CPUQuota={self.cpu_percent}%")
        if self.memory_mib:
            args.append(f"--property=MemoryMax={self.memory_mib}M")
        if self.tasks:
            args.append(f"--property=TasksMax={self.tasks}")
        return [*args, "--", sys.executable, "-I", str(Path(__file__).resolve()),
                str(net_inode), *self.arguments(), *argv]

    def verify(self, directory):
        if self.cpu_percent:
            quota, period = (directory / "cpu.max").read_text().split()
            if int(quota) * 100 > self.cpu_percent * int(period):
                raise ValueError("CPU quota not applied")
        if self.memory_mib and int((directory / "memory.max").read_text()) > self.memory_mib * 1048576:
            raise ValueError("memory limit not applied")
        if self.tasks and int((directory / "pids.max").read_text()) > self.tasks:
            raise ValueError("task limit not applied")


def verify_home_volume(home: Path, maximum_mib: int) -> int:
    """Require a pre-provisioned bounded filesystem including all home writes."""
    if maximum_mib <= 0 or home.is_symlink() or not home.is_mount():
        raise ValueError("--home-max-mib requires a separate bounded home mount")
    root = home.resolve(strict=True)
    # mountinfo escapes whitespace and backslashes. Compare encoded names.
    name = str(root).replace(chr(92), r"\134").replace(" ", r"\040").replace(
        "\t", r"\011").replace("\n", r"\012")
    matches = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left, right = line.split(" - ", 1)
        fields = left.split()
        if fields[4].startswith(name + "/"):
            raise ValueError("nested home mounts are unsupported")
        if fields[4] == name:
            matches.append((fields[3], right.split()[0]))
    if len(matches) != 1 or matches[0] not in {("/", "ext4"), ("/", "xfs"), ("/", "tmpfs")}:
        raise ValueError("unsupported home filesystem or bind mount")
    stats = os.statvfs(root)
    capacity = stats.f_blocks * stats.f_frsize
    if not 0 < capacity <= maximum_mib * 1048576:
        raise ValueError("home filesystem exceeds requested capacity")
    return capacity


def add_limits(parser):
    parser.add_argument("--cpu-percent", type=int, help="CPU quota, 100 equals one CPU")
    parser.add_argument("--memory-mib", type=int, help="cgroup memory ceiling in MiB")
    parser.add_argument("--tasks", type=int, help="maximum cgroup tasks including threads")


def requested_limits(args):
    return Limits(args.cpu_percent, args.memory_mib, args.tasks)


def resource_plan(profile, hardware, limits):
    legacy = {"logical_cpus": profile.synthetic_cpu_count, "ram_mib": profile.synthetic_ram_mb,
              "disk_mib": profile.synthetic_disk_mb}
    declared = {"logical_cpus": hardware.logical_cpus, "ram_mib": hardware.ram_mb,
                "disk_mib": hardware.disk_size_mb}
    return {"version": 1, "source": "identity.hardware", "declared": declared,
            "ignored_legacy_differences": [key for key in legacy if legacy[key] != declared[key]],
            "requested_limits": asdict(limits)}


if __name__ == "__main__":
    # Run only in the transient scope. Never launch an unbounded fallback.
    try:
        args = sys.argv[1:]
        create = args[0] == "--scope"
        if create:
            args = args[1:]
        inode = int(args[0])
        limits = Limits(*(int(value) or None for value in args[1:4]))
        if inode and os.stat("/proc/self/ns/net").st_ino != inode:
            sys.exit("Network namespace changed during scope setup")
        if create:
            if not os.getuid() or not inode or not limits.enabled():
                sys.exit("Invalid scope request")
            cmd = limits.command(args[4:], inode)
            os.execv(cmd[0], cmd)
        group = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                     if line.startswith("0::/"))
        limits.verify(Path("/sys/fs/cgroup") / group.lstrip("/"))
    except (StopIteration, OSError, ValueError) as exc:
        sys.exit(f"Cannot verify requested resource limits: {exc}")
    print("Verified cgroup limits", asdict(limits), flush=True)
    os.execvpe(args[4], args[4:], {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"})
