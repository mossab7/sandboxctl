"""Private, non-activating Secret Service for Launcher 2."""

import os
import re
import secrets
import subprocess
from pathlib import Path

BUS_CONFIG = """<busconfig>
  <type>session</type>
  <listen>unix:path=/run/appsbx/session-bus</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow user="*"/>
    <allow own="org.freedesktop.secrets"/>
    <allow own="org.gnome.keyring"/>
    <allow send_destination="*"/>
    <allow receive_sender="*"/>
  </policy>
</busconfig>
"""

START = """#!/bin/sh
set -eu
umask 077
IFS= read -r unlock || exit 1
[ -n "$unlock" ] || exit 1
printf '%s' "$unlock" | /usr/bin/gnome-keyring-daemon --unlock --components=secrets --control-directory=/run/appsbx/keyring >/dev/null
unset unlock
/usr/bin/gnome-keyring-daemon --start --components=secrets --control-directory=/run/appsbx/keyring >/dev/null
for retry in 1 2 3 4 5 6 7 8 9 10; do
    result=$(/usr/bin/dbus-send --session --print-reply --reply-timeout=1000 --dest=org.freedesktop.secrets /org/freedesktop/secrets/collection/login org.freedesktop.DBus.Properties.Get string:org.freedesktop.Secret.Collection string:Locked 2>/dev/null) || result=
    case "$result" in
        *"boolean false") exec "$@" ;;
        *"boolean true") echo 'AppSBX: incorrect sandbox keyring passphrase' >&2; exit 1 ;;
    esac
    sleep 0.1
done
echo 'AppSBX: private Secret Service failed to start' >&2
exit 1
"""


def prompt(profile: str, home: Path) -> bytes:
    """Use a dedicated sandbox password, never a desktop keyring password."""
    dialog = subprocess.run(
        ["/usr/bin/zenity", "--entry", "--hide-text", "--no-markup",
         f"--title=AppSBX - {profile}",
         f"--text=Enter the existing sandbox passphrase for {profile}.\n"
         "AppSBX will remember it in your desktop keyring after a normal exit.\n"
         "Never enter your Linux, Google or Ankama password here."],
        stdout=subprocess.PIPE, check=False,
    )
    if dialog.returncode == 1:
        raise ValueError("Sandbox keyring unlock cancelled")
    if dialog.returncode:
        raise ValueError(f"Zenity keyring dialog failed (exit {dialog.returncode})")
    return _validate(dialog.stdout.removesuffix(b"\n"))


def _validate(value: bytes) -> bytes:
    if not value or len(value) > 1024 or b"\n" in value or b"\0" in value:
        raise ValueError("Invalid sandbox keyring passphrase")
    return value


def _desktop(action: str, identifier: str, password: bytes = b"") -> bytes:
    # The GUI can use a venv without the system's GObject bindings.
    try:
        result = subprocess.run(
            ["/usr/bin/python3", "-I", str(Path(__file__).with_name("desktop_secret.py")),
             action, identifier], input=password, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=60, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Desktop keyring unavailable. Unlock your desktop keyring and "
                         "check the Python libsecret bindings, then retry.") from exc
    return result.stdout


def _identifier(state: Path, *, create: bool) -> str | None:
    # Only the random lookup ID lives on disk, outside the guest-writable home.
    path = state / "launcher-keyring.id"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if not create:
            return None
        identifier = secrets.token_hex(16)
        with path.open("x", encoding="ascii") as stream:
            stream.write(identifier)
        return identifier
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(33)
    if not re.fullmatch(b"[0-9a-f]{32}", data):
        raise ValueError("Invalid sandbox keyring identifier")
    return data.decode("ascii")


def unlock(profile: str, home: Path) -> tuple[bytes, str | None]:
    """Called under the profile lifecycle lock. Return a pending migration ID if needed."""
    identifier = _identifier(home.parent, create=True)
    saved = _desktop("lookup", identifier)
    if saved:
        return _validate(saved), None
    if (home / ".local/share/keyrings/login.keyring").is_file():
        return prompt(profile, home), identifier
    password = secrets.token_hex(32).encode("ascii")
    remember(identifier, password)
    return password, None


def remember(identifier: str, password: bytes) -> None:
    _desktop("store", identifier, password)
    if not secrets.compare_digest(_desktop("lookup", identifier), password):
        raise ValueError("Could not verify the saved desktop keyring entry")


def forget(state: Path) -> None:
    identifier = _identifier(state, create=False)
    if identifier is not None:
        _desktop("clear", identifier)
        if _desktop("lookup", identifier):
            raise ValueError("Could not remove the desktop keyring entry")
