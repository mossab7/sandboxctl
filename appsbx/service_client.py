"""Standalone guest API. Requires only Python's standard library."""
import json
from pathlib import Path
import socket


def requests(operation="list", folder=Path("/run/appsbx-services")):
    with socket.socket(socket.AF_UNIX) as client:
        client.connect(str(folder / "socket"))
        client.sendall((folder / "key").read_bytes() + b" " + operation.encode() + b"\n")
        with client.makefile("rb") as stream:
            for line in stream:
                yield json.loads(line)
                if operation != "subscribe":
                    return
