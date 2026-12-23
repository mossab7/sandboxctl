"""Private, non-activating Secret Service for Launcher 2."""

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
    def ask(action):
        dialog = subprocess.run(
            ["/usr/bin/zenity", "--entry", "--hide-text", "--no-markup",
             # The GUI uses LC_ALL=C. Zenity rejects non-ASCII arguments there.
             f"--title=AppSBX - {profile}",
             f"--text={action} sandbox-only passphrase for {profile}.\n"
             "Use a unique passphrase for this sandbox. Keep it for future launches.\n"
             "Never enter your Linux, Google or Ankama password here."],
            stdout=subprocess.PIPE, check=False,
        )
        if dialog.returncode == 1:
            raise ValueError("Sandbox keyring unlock cancelled")
        if dialog.returncode:
            raise ValueError(f"Zenity keyring dialog failed (exit {dialog.returncode})")
        password = dialog.stdout.removesuffix(b"\n")
        if not password or len(password) > 1024 or b"\n" in password or b"\0" in password:
            raise ValueError("A non-empty sandbox passphrase is required")
        return password

    if (home / ".local/share/keyrings/login.keyring").is_file():
        return ask("Enter")
    password = ask("Create new")
    if password != ask("Confirm new"):
        raise ValueError("Sandbox passphrases did not match")
    return password
