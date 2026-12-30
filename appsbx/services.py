"""Host-only discovery and profile policy. Never send discovery rows to guests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

FIELDS = ("name", "state", "cpu_ms", "rss_kib", "threads")
POLICY = "host-services.json"
LIVE = "host-services-live.json"
LIMIT = 1000
BROKER_LIMIT = 128
TASK = re.compile(r"[A-Za-z0-9_.@+-]{1,15}")
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE") // 1024
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


# One-click groups of units. A unit joins the first group that matches it.
GROUPS = {
    "Network": r"NetworkManager|ModemManager|wpa_supplicant|iwd|avahi-|connman|dhc|dnsmasq|ssh|openvpn|"
               r"wg-quick|tailscale|firewalld|chrony|ntp|networkd-dispatcher|rpcbind|nfs|smbd|nmbd|"
               r"systemd-(networkd|resolved|timesyncd)",
    "Operating system": r"systemd-|accounts-daemon|polkit|cron|rsyslog|udisks2|upower|snapd|fwupd|"
                        r"power-profiles-daemon|thermald|rtkit-daemon|unattended-upgrades|packagekit|"
                        r"irqbalance|acpid|auditd|switcheroo-control|getty@",
    "Sound and devices": r"pipewire|wireplumber|pulseaudio|filter-chain|alsa|bluetooth|cups|colord|"
                         r"iio-sensor-proxy|bolt|fprintd|pcscd|saned",
    "Desktop": r"gdm|sddm|lightdm|gnome-|org\.gnome\.|org\.kde\.|plasma-|gvfs-|xdg-|at-spi-|dconf|"
               r"evolution-|tracker-|gcr-|org\.freedesktop\.IBus",
    "D-Bus": r"dbus\.service$|dbus-broker\.service$",
}


def group_members(rows):
    """Sort running units and every D-Bus name into the one-click groups."""
    groups = {title: [] for title in GROUPS}
    for key, row in rows.items():
        kind = key.partition(":")[0]
        if kind in ("bus", "session"):
            groups["D-Bus"].append(key)
        elif kind in ("system", "user") and row.get("pid"):
            for title, pattern in GROUPS.items():
                if re.match(pattern, row["name"]):
                    groups[title].append(key)
                    break
    return groups


def task_name(name):
    name = name.removesuffix(".service")
    if re.fullmatch(r"[a-z]{2,4}(\.[\w@-]+){2,}", name):
        # org.freedesktop.login1 and its siblings differ only at the end.
        name = name.rpartition(".")[2]
    return re.sub(r"[^A-Za-z0-9_.@+-]", "_", name)[:15] or "service"


def validate(policy):
    if not isinstance(policy, dict) or len(policy) > LIMIT:
        raise ValueError("Select at most 1,000 services")
    brokers = 0
    for key, item in policy.items():
        if not isinstance(key, str) or not re.fullmatch(r"(system|user|bus|session|proc):[!-~]{1,300}", key) or not isinstance(item, dict):
            raise ValueError("Invalid service identity")
        fields = item.get("fields")
        if (item.get("mode") not in ("placeholder", "broker")
                or not isinstance(item.get("name"), str) or not item["name"].isprintable()
                or not 1 <= len(item["name"]) <= 255
                or not isinstance(item.get("task"), str) or not TASK.fullmatch(item["task"])
                or not isinstance(fields, list) or not all(f in FIELDS for f in fields)):
            raise ValueError("Invalid service permissions or task name (1–15 ASCII letters, digits or _.@+-)")
        if item["mode"] == "broker":
            brokers += 1
            if len(fields) > len(FIELDS) or len(set(fields)) != len(fields):
                raise ValueError("Repeated metadata field")
            if not fields:
                raise ValueError("Select at least one metadata field")
    if brokers > BROKER_LIMIT:
        raise ValueError(f"Select at most {BROKER_LIMIT} metadata sources")
    return policy


def load_policy(root):
    try:
        return validate(json.loads((root / POLICY).read_text()))
    except FileNotFoundError:
        return {}


def sample(pid):
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_bytes()
        head, rest = raw.rsplit(b") ", 1)
        parts = rest.split()
        name = head.split(b"(", 1)[1].decode(errors="replace")
        return dict(pid=int(pid), parent=int(parts[1]), start=int(parts[19]),
                    name="".join(c if c.isprintable() else "?" for c in name) or "?",
                    state="stopped" if parts[0] in (b"Z", b"X") else "running",
                    cpu_ms=(int(parts[11]) + int(parts[12])) * 1000 // HZ,
                    rss_kib=int(parts[21]) * PAGE, threads=int(parts[17]))
    except (OSError, ValueError, IndexError):
        return None


def command(*args):
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=3, text=True, errors="replace", env=dict(os.environ, LC_ALL="C"))
        return p.stdout if not p.returncode else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def discover(wanted=None):
    """Unit and bus ownership follow names. Unmanaged tasks are incarnation-only."""
    rows = {}
    kinds = {key.partition(":")[0] for key in wanted} if wanted is not None else None

    def add(key, name, desc, pid, state="running", expected=None):
        if wanted is not None and key not in wanted:
            return
        data = sample(pid) if pid else None
        if expected is not None and (not data or data["start"] != expected):
            return
        rows[key] = {**(data or {}), "name": name, "description": desc,
                     "state": data["state"] if data and state == "running" else state}

    for kind, flag in (("system", "--system"), ("user", "--user")):
        if kinds is not None and kind not in kinds:
            continue
        units = ["*.service"] if wanted is None else [
            key.partition(":")[2] for key in wanted if key.startswith(kind + ":")]
        args = ("systemctl", flag, "show", "--property=Id,MainPID,Description,ActiveState", "--", *units)
        result = command(*args)
        if result is None:
            continue
        for group in result.split("\n\n"):
            unit = dict(line.split("=", 1) for line in group.splitlines() if "=" in line)
            name = unit.get("Id")
            if name and (wanted is not None or unit.get("ActiveState") == "active"):
                pid = int(unit.get("MainPID") or 0)
                add(kind + ":" + name, name, unit.get("Description", ""), pid,
                    "running" if unit.get("ActiveState") == "active" else "stopped")
        if wanted is not None:
            # Bracket procfs sampling with two ownership snapshots. Fail closed
            # for just the unit that changed, without publishing a stale PID.
            confirmed = set()
            for group in (command(*args) or "").split("\n\n"):
                props = dict(line.split("=", 1) for line in group.splitlines() if "=" in line)
                confirmed.add((props.get("Id"), int(props.get("MainPID") or 0)))
            for name in units:
                key = kind + ":" + name
                if (name, rows.get(key, {}).get("pid", 0)) not in confirmed:
                    rows.pop(key, None)
    for kind, flag in (("bus", "--system"), ("session", "--user")):
        if kinds is not None and kind not in kinds:
            continue
        args = ("busctl", flag, "--no-pager", "--no-legend", "list")
        for line in (command(*args) or "").splitlines():
            cols = line.split()
            if len(cols) >= 3 and not cols[0].startswith(":") and cols[1].isdigit():
                add(kind + ":" + cols[0], cols[0], "D-Bus · " + cols[2], int(cols[1]))
        if wanted is not None:
            confirmed = {tuple(line.split()[:2]) for line in (command(*args) or "").splitlines()}
            for key in wanted:
                if key.startswith(kind + ":") and key in rows:
                    if (rows[key]["name"], str(rows[key].get("pid"))) not in confirmed:
                        rows.pop(key)
    if wanted is None:
        for path in Path("/proc").iterdir():
            if path.name.isdigit() and (data := sample(path.name)):
                key = f"proc:{BOOT}:{data['pid']}:{data['start']}"
                rows[key] = dict(data, description="Process · PID " + path.name)
    else:
        for key in wanted:
            parts = key.split(":")
            if len(parts) == 4 and parts[:2] == ["proc", BOOT] and all(p.isdigit() for p in parts[2:]):
                add(key, wanted[key]["name"], "", int(parts[2]), expected=int(parts[3]))
    return rows
