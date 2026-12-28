"""Bounded, per-launch Unix socket broker. No client-supplied host lookups."""
import asyncio
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import json
import os
import select
import shutil
import sys
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import tempfile

from .paths import PROJECT_ROOT
from .services import LIVE, discover, sample, validate


def packet(value):
    return json.dumps(value, separators=(",", ":")).encode() + b"\n"


def namespace_init(pid):
    """Find the outer guest init, including for reparented and nested clients."""
    for _ in range(256):
        row = sample(pid)
        if not row:
            return None
        status = Path(f"/proc/{pid}/status").read_bytes().splitlines()
        ids = next((line.split()[1:] for line in status if line.startswith(b"NSpid:")), [])
        if len(ids) < 2:
            return None
        if ids[1] == b"1":
            return pid, row["start"]
        pid = row["parent"]
    return None


def belongs_to_controller(init, controller):
    # The root helper, sudo and the syscall guard can add intermediate parents.
    pid = init[0]
    for _ in range(256):
        if pid == controller:
            return True
        row = sample(pid)
        if not row or row["parent"] <= 1:
            return False
        pid = row["parent"]
    return False


async def bounded(awaitable, seconds):
    # wait_for creates an extra Task on 3.10/11. Retain it on Python 3.10.
    if hasattr(asyncio, "timeout"):
        async with asyncio.timeout(seconds):
            return await awaitable
    return await asyncio.wait_for(awaitable, seconds)


class Broker:
    def __init__(self, folder, policy, root=None):
        self.folder, self.root = folder, root
        self.controller = os.getpid()
        self.init_fd = None
        self.handlers = set()
        self.token = secrets.token_hex(32)
        self.allowed = {k: v for k, v in validate(policy).items() if v["mode"] == "broker"}
        self.count = len(policy) - len(self.allowed)
        self.cache = {}
        self.listing = b"[]\n"
        self.identities = {}
        self.watchers = set()
        self.fds = {}
        self.stats = {}
        self.clients = 0
        self.registry = None
        self.init = None
        self.dirty = asyncio.Event()

    def notify(self, key):
        fd = self.fds.pop(key, None)
        if fd is not None:
            asyncio.get_running_loop().remove_reader(fd)
            os.close(fd)
        self.dirty.set()

    def refresh(self, rows):
        cache = {}
        for i, (key, rule) in enumerate(self.allowed.items()):
            row = rows.get(key, {})
            ident = (row.get("pid"), row.get("start"))
            previous = self.identities.get(key)
            if previous != ident:
                self.notify(key)
                self.identities[key] = ident
                if ident[0] and hasattr(os, "pidfd_open"):
                    try:
                        fd = os.pidfd_open(ident[0])
                    except OSError:
                        pass
                    else:
                        current = sample(ident[0])
                        if not current or current["start"] != ident[1]:
                            os.close(fd)
                            row = {}
                            self.identities.pop(key, None)
                        else:
                            self.fds[key] = fd
                            asyncio.get_running_loop().add_reader(fd, self.notify, key)
            tag = str(i)
            values = dict(row, state=row.get("state", "stopped"), name=rule["name"])
            public = {f: values[f] for f in rule["fields"] if f in values}
            cache[tag] = dict(public, source="host", id=tag)
            if ("state" in public and tag in self.cache and
                    (previous != ident or self.cache[tag]["state"] != public["state"])):
                event = packet(dict(cache[tag], event="restart" if previous and previous[0] and ident[0]
                                    else public["state"]))
                for queue in self.watchers:
                    if queue.full():
                        queue.get_nowait()
                    queue.put_nowait(event)
        changed = cache != self.cache
        self.cache = cache
        if changed:
            self.listing = packet(list(cache.values()))
            self.stats = {tag.encode(): packet(row) for tag, row in cache.items()}
            self.publish()

    def publish(self):
        if self.registry and self.root:
            path = self.root / LIVE
            tmp = path.with_suffix(".new")
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
                json.dump(dict(self.registry, host=list(self.cache.values())), output)
            tmp.replace(path)

    def register(self, pid):
        if self.registry or not self.root:
            return False
        if not (self.folder / "services").samefile(f"/proc/{pid}/exe"):
            return False
        self.init = namespace_init(pid)
        parent = sample(pid)
        if not parent or not self.init or not belongs_to_controller(self.init, self.controller):
            return False
        children = {}
        for child in Path(f"/proc/{pid}/task/{pid}/children").read_text().split():
            row = sample(child)
            if row and row["parent"] == pid:
                children[child + ":" + str(row["start"])] = row["name"]
        if len(children) != self.count or namespace_init(pid) != self.init:
            return False
        if hasattr(os, "pidfd_open"):
            try:
                self.init_fd = os.pidfd_open(self.init[0])
            except OSError as exc:
                if exc.errno != errno.ENOSYS:
                    return False
            else:
                self.loop.add_reader(self.init_fd, self.stop)
        if namespace_init(pid) != self.init:
            self.stop()
            return False
        # Registration is complete before the first guest app can run.
        # Retire both the bootstrap capability and the supervisor input.
        (self.folder / "tasks").unlink()
        self.token = secrets.token_hex(32)
        (self.folder / "key").unlink()
        if self.allowed:
            write_key(self)
        self.registry = dict(root=self.init, children=children)
        self.publish()
        return True

    async def client(self, reader, writer):
        queue = None
        self.handlers.add(asyncio.current_task())
        self.clients += 1
        try:
            cred = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            pid, uid, _ = struct.unpack("3i", cred)
            if self.clients > 64 or uid != os.getuid() or pid <= 0:
                return
            registered = bool(self.registry)
            if registered:
                peer = sample(pid)
                if not peer or namespace_init(pid) != self.init:
                    return
                current = sample(pid)
                if not current or current["start"] != peer["start"]:
                    return
            while True:
                line = await bounded(reader.readline(), 15)
                if not line.endswith(b"\n") or self.done.is_set():
                    break
                token, _, op = line.rstrip(b"\n").partition(b" ")
                if not secrets.compare_digest(token, self.token.encode()):
                    return
                if not registered:
                    if op != b"register" or not self.register(pid):
                        return
                    if not self.allowed:
                        # Registration is the only operation in viewer/placeholder-only mode.
                        self.server.close()
                    writer.write(b"ok\n")
                    await writer.drain()
                    return
                elif op == b"list":
                    data = self.listing
                elif op.startswith(b"stats ") and op[6:] in self.stats:
                    data = self.stats[op[6:]]
                elif op == b"subscribe":
                    queue = asyncio.Queue(32)
                    self.watchers.add(queue)
                    writer.write(self.listing)
                    while not reader.at_eof():
                        try:
                            event = await asyncio.wait_for(queue.get(), 5)
                        except asyncio.TimeoutError:
                            event = b'{"event":"heartbeat"}\n'
                        writer.write(event)
                        await bounded(writer.drain(), 3)
                    return
                else:
                    data = b'{"error":"denied"}\n'
                writer.write(data)
                await bounded(writer.drain(), 3)
                await asyncio.sleep(0)  # fairness for pipelined requests
        except (OSError, ValueError, asyncio.TimeoutError):
            pass
        finally:
            self.handlers.discard(asyncio.current_task())
            self.clients -= 1
            self.watchers.discard(queue)
            writer.close()

    async def monitor(self, flag):
        unit, bus = ("system:", "bus:") if flag == "--system" else ("user:", "session:")
        rules = []
        if any(key.startswith(unit) for key in self.allowed):
            rules.append("type='signal',sender='org.freedesktop.systemd1',"
                         "interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',"
                         "arg0='org.freedesktop.systemd1.Unit'")
        for key in self.allowed:
            if key.startswith(bus) and key[len(bus):].replace(".", "").replace("_", "").replace("-", "").isalnum():
                rules.append("type='signal',interface='org.freedesktop.DBus',"
                             f"member='NameOwnerChanged',arg0='{key[len(bus):]}'")
        if not rules:
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                "setpriv", "--pdeathsig", "KILL", "dbus-monitor", flag, "--profile", *rules,
                stdin=subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            return
        try:
            while await proc.stdout.readline():
                self.dirty.set()
        finally:
            if proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def run(self, ready):
        self.loop = asyncio.get_running_loop()
        self.done = asyncio.Event()
        self.server = await asyncio.start_unix_server(self.client, self.folder / "socket", limit=256,
                                                      start_serving=False)
        try:
            await self.serve(ready)
        finally:
            self.server.close()
            for handler in tuple(self.handlers):
                handler.cancel()
            await asyncio.gather(*self.handlers, return_exceptions=True)
            await self.server.wait_closed()
            if self.init_fd is not None:
                self.loop.remove_reader(self.init_fd)
                os.close(self.init_fd)
            for key in list(self.fds):
                self.notify(key)

    async def serve(self, ready):
        if self.allowed:
            self.refresh(await asyncio.to_thread(discover, self.allowed))
        (self.folder / "socket").chmod(0o600)
        await self.server.start_serving()
        monitors = []
        for flag, kinds in (("--system", ("system:", "bus:")), ("--session", ("user:", "session:"))):
            if any(key.startswith(kinds) for key in self.allowed):
                monitors.append(asyncio.create_task(self.monitor(flag)))
        ready.set()
        try:
            while self.allowed and not self.done.is_set():
                self.dirty.clear()
                try:
                    await asyncio.wait_for(self.dirty.wait(), 2)
                except asyncio.TimeoutError:
                    pass
                if self.done.is_set():
                    break
                await asyncio.sleep(.2)
                if not self.done.is_set():
                    self.refresh(await asyncio.to_thread(discover, self.allowed))
            await self.done.wait()
        finally:
            for task in monitors:
                task.cancel()
            await asyncio.gather(*monitors, return_exceptions=True)

    def stop(self):
        if self.init_fd is not None:
            self.loop.remove_reader(self.init_fd)
        self.done.set()
        self.dirty.set()


def build(folder):
    binary = folder / "services"
    subprocess.run([os.environ.get("CC", "cc"), "-O2", "-Wall", "-Wextra",
                    str(PROJECT_ROOT / "native/services.c"), "-o", str(binary)], check=True)
    return binary


def write_key(broker):
    fd = os.open(broker.folder / "key", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write(broker.token)


def stage(folder, root, policy):
    # Cache only in the private host profile, never in guest-writable home.
    source = PROJECT_ROOT / "native/services.c"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cache = root / (".services-" + digest)
    if not cache.exists():
        with tempfile.TemporaryDirectory(dir=root) as build_dir:
            binary = build(Path(build_dir))
            binary.chmod(0o500)
            binary.replace(cache)
    if (cache.is_symlink() or not cache.is_file() or cache.stat().st_uid != os.getuid()
            or cache.stat().st_mode & 0o022):
        raise ValueError("unsafe services helper")
    shutil.copyfile(cache, folder / "services")
    (folder / "services").chmod(0o500)
    shutil.copyfile(PROJECT_ROOT / "appsbx/service_client.py", folder / "service_client.py")
    tasks = [item["task"] for item in policy.values() if item["mode"] == "placeholder"]
    (folder / "tasks").write_text("".join(t + "\n" for t in tasks))


def worker():
    # The launch controller is the sole writer of this pipe. EOF also covers
    # SIGKILL, when Python context managers in that process cannot run.
    root_name, tmp, policy = json.loads(sys.stdin.buffer.readline())
    root = Path(root_name)
    controller = os.getppid()
    folder = Path(tmp)
    try:
        broker = Broker(folder, policy, root)
        broker.controller = controller
        stage(folder, root, policy)
        write_key(broker)

        class Ready:
            def set(self):
                print("ready", flush=True)

                def disconnected():
                    broker.loop.remove_reader(0)
                    broker.stop()
                broker.loop.add_reader(0, disconnected)

        try:
            asyncio.run(broker.run(Ready()))
        finally:
            (root / LIVE).unlink(missing_ok=True)
            (root / LIVE).with_suffix(".new").unlink(missing_ok=True)
    finally:
        shutil.rmtree(folder)


@contextmanager
def launch(root, policy, argv):
    validate(policy)
    if "--" not in argv or "--unshare-pid" not in argv[:argv.index("--")]:
        raise ValueError("Host Services requires a private PID namespace")
    # Serialise publication and cleanup for callers outside the CLI profile lock.
    fd = os.open(root / ".services.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with (os.fdopen(fd, "w") as lock,
          tempfile.TemporaryDirectory(prefix="appsbx-services-", dir="/tmp") as tmp):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        (root / LIVE).unlink(missing_ok=True)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                "from appsbx.service_broker import worker; worker()")
        with subprocess.Popen([sys.executable, "-I", "-c", code, str(PROJECT_ROOT)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              pass_fds=(lock.fileno(),), start_new_session=True) as proc:
            try:
                proc.stdin.write(packet([str(root), tmp, policy]))
                proc.stdin.flush()
                if not select.select([proc.stdout], [], [], 30)[0]:
                    raise TimeoutError("service startup timed out")
                if proc.stdout.readline() != b"ready\n":
                    raise RuntimeError("service initialization failed")
                pos = argv.index("--")
                target = "/run/appsbx-services"
                yield [*argv[:pos], "--ro-bind", tmp, target, "--", target + "/services",
                       "start", *argv[pos + 1:]]
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    proc.wait(timeout=16)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                (root / LIVE).unlink(missing_ok=True)
                (root / LIVE).with_suffix(".new").unlink(missing_ok=True)
