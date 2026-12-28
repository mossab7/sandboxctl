# AppSBX

**0.2.0rc1 · Local release candidate.** [Validation and limitations](docs/RELEASE-CANDIDATE.md) · [Changelog](CHANGELOG.md)

[How AppSBX works and remaining gaps](docs/APPSBX-REPORT.md) · [Desktop tour and screenshots](docs/desktop/README.md)

AppSBX downloads the official Ankama Launcher, then launches it in separate Linux sandbox
profiles. Each realm has its own private application state, persistent
identity, and explicitly selected network path. The launcher and downloaded
game payload are managed separately so downloaded Dofus files do not have to
be duplicated for every realm.

Use **Sandbox actions → Host Services** to add sleeping test processes or
share selected read-only service statistics with a sandbox. Both are disabled
by default. See [configuration and guest API](docs/HOST-SERVICES.md) and
[hardening and benchmark results](docs/HOST-SERVICES-HARDENING.md).

## Install

Requirements: Linux x86-64, Python 3.10 or later, and one of `apt`, `dnf`,
`pacman`, or `zypper`. The installer detects the rest of the required host
tools and downloads the Linux launcher only from Ankama's published HTTPS
endpoint.

```bash
./install.sh check
./install.sh plan
./install.sh --yes
appsbx-gui
```

The installer installs and checks PySide6 in a private virtual environment.
If your shell cannot find `appsbx-gui`, run `~/.local/bin/appsbx-gui`.
When PySide6 is missing, `./appsbx-gui` reuses the installed launcher or
sets up a private environment in the checkout. Run it as your regular user.

The default installation downloads, validates, extracts, and stages the
official Ankama Launcher into owner-only managed storage. No launcher path is
required. The GUI's **Settings → Choose launcher** option remains an advanced
recovery override; it copies the selected source rather than mounting it.

For a noninteractive install:

```bash
./install.sh --yes --skip-launcher-download
```

Use `--launcher /path/to/Ankama.AppImage` only as an advanced local override.
`--dry-run` prints planned actions without changing files. The installer
requires `--yes` before installing system packages or the narrowly restricted
real-network helper.

For Ankama Launcher 2, choose the original **AppImage** in Settings. The
launcher needs it for the startup update check. AppSBX keeps one additional
private copy per managed version, shared read-only across instances. An
extracted AppDir alone can stall on the splash screen. To upgrade, import
the new AppImage through Settings. In-place self-updates are unsupported.

Before the first launch, run `./install.sh check` from a normal terminal. It
starts a test sandbox and reports the known problems that block a launch.

**IPv4 forwarding.** Nothing to set up. While a sandbox is online, AppSBX
enables forwarding for its own link and the selected network interface only, and
blocks other devices from routing through this computer. It restores the
previous setting when the last sandbox closes.

**Ubuntu 24.04 and later.** AppArmor blocks Bubblewrap from creating a sandbox
unless a profile allows it. The installer detects this and asks before it adds
one. `--yes` does not answer that question. For an unattended installation, add
`--allow-bubblewrap`. The profile is `/etc/apparmor.d/bwrap`:

```text
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
```

This lifts the restriction for every program started through Bubblewrap, not
only AppSBX. `uninstall` leaves the profile in place, because other programs may
rely on it by then. To remove it:

```bash
sudo apparmor_parser -R /etc/apparmor.d/bwrap && sudo rm /etc/apparmor.d/bwrap
```

## Browser for links

Links open in a private copy of your default browser. Chrome, Chromium, Brave,
Edge, Vivaldi and Firefox are supported as system packages, and Chromium, Brave
and Firefox also as Snaps. Otherwise AppSBX uses another supported browser and
says so in the sandbox log. Flatpak browsers are not supported. Your own browser
profile, cookies and passwords are never copied. A browser update is picked up
at the next launch, which prepares a new copy.

## Keeping your username out of sandboxes

Programs in a sandbox can read its list of mounts, which includes the host
folder behind each one. AppSBX therefore keeps its data in
`/var/lib/appsbx/data`, private to your account. The installer creates that
folder, and later updates keep using the folder already in use.

Older installations have their data in your home directory, which shows your
username, though not your files. To move it, close every sandbox and run:

```bash
sudo install -d -m 0755 /var/lib/appsbx
sudo install -d -m 0700 -o "$(id -u)" -g "$(id -g)" /var/lib/appsbx/data
find ~/.local/state/appsbx -mindepth 1 -maxdepth 1 ! -name .appsbx-state -exec mv -t /var/lib/appsbx/data {} +
./install.sh --update --yes --state-dir /var/lib/appsbx/data
```

Later updates and `uninstall` find the folder by themselves. The mount list
still shows that AppSBX is in use.

## Launcher 2 sign-in

New Launcher 2 instances get an independent random 256-bit password on
first use. AppSBX saves it through the desktop Secret Service and verifies
it before starting the guest. Later launches retrieve it automatically.
Your desktop may ask to unlock its keyring. Linux network authorization
is separate and unchanged.

Each instance runs its own D-Bus session and GNOME Keyring inside Bubblewrap.
The host controller passes only that instance's password through standard
input to the startup helper. The launcher inherits no desktop bus socket.
All programs in one instance share its unlocked guest keyring. The profile
stores a random lookup ID outside the guest home. The password is absent
from command arguments, environment variables and profile metadata.

Cloning creates an independent instance. Deleting an instance in AppSBX
removes its desktop keyring entry. Deleting directories manually bypasses
this cleanup. Keep your desktop keyring available when moving or backing
up an instance. Losing the entry can make saved guest sessions inaccessible.
If the desktop service fails, unlock it and retry. AppSBX does not fall
back to a plaintext password file.

For an older instance with a manual passphrase, enter that sandbox's
existing passphrase once and quit the launcher normally. After a clean
exit AppSBX saves it for future launches. Cancelling, entering an incorrect
passphrase or forcibly stopping the launcher can require another prompt.

On Debian/Ubuntu, older installations may need `gnome-keyring`, `dbus`,
`libsecret-1-0`, `python3-gi`, `gir1.2-secret-1` and `zenity`. AppSBX uses
the system Python for desktop Secret Service access, independently of Qt's
virtual environment. The Wi-Fi test completed Google sign-in in the private browser.
When Chrome prompts, choose **Open xdg-open**. In Firefox, choose **Open Link**. The Launcher 2 broker
forwards the login callback to the running launcher within the same
instance. Other custom links are blocked. No host protocol registration
is required. Avoid sharing complete authentication logs or callback URLs.

## Online mode and graphics

The GUI uses the selected IPv4 route and hardware graphics by default. In Settings, use **Test GLX** to check acceleration. Run `python3 -m appsbx.diagnostic --network-install` to verify the installed helper files. To check hardware GLX and a verified TLS connection from one disposable guest, run `python3 -m appsbx.diagnostic --online wifi --graphics glx`. See [requirements, results and upgrade notes](docs/DIAGNOSTIC.md#live-selected-egress-verification).

**Upgrade older installations before using online profiles 53–55.** The old routing table assignments overlapped Linux system tables. Update the controller and helpers together.

## First run

1. Run `appsbx-gui` and use **New sandbox** to name a realm and select its network path.
2. Launch it, sign in to the official launcher, and confirm Dofus installation.
3. Close Zaap after the download completes.

After a clean launcher exit, AppSBX checks the official game manifest and
copies only its listed files to an immutable managed snapshot. Future realms
materialize that snapshot into their own writable game directory at the
expected location. On filesystems supporting reflinks this is block-level
copy-on-write; elsewhere it is a normal private copy. This is deliberate:
Zaap must create a per-realm release marker before it recognizes an existing
game as installed. No writable game files, logins, cookies, settings, key
material, logs, locks, or caches are shared between realms.

When an official update is required, stop all realms and choose **Update shared
game…**. It opens one temporary private update session. Download the official
update there and close Zaap. AppSBX then checks and publishes a new snapshot.
It never modifies another realm's game directory. Existing realms retain their
known-good private game view; newly created realms use the newly published
snapshot. Refreshing an existing realm is intentionally a separate, explicit
maintenance action rather than an automatic cross-realm update.

## Updating and removal

```bash
./install.sh --update --yes
python3 -m appsbx.install uninstall
python3 -m appsbx.install uninstall --purge-state   # deletes every realm
```

An update preserves the managed launcher, game snapshots, and realm state.
Removal preserves state unless `--purge-state` is explicitly supplied.

## Boundaries and support

The namespace backend requires no hypervisor. For a disposable offscreen GPU
test, run `python3 -m appsbx.diagnostic --graphics egl`. It uses one render
node without connecting to the host desktop. See [offscreen mode](docs/DIAGNOSTIC.md#lightweight-offscreen-mode).

The GUI uses hardware graphics and the native desktop by default. GPU
acceleration necessarily exposes the real render device and driver to graphics
APIs; this is not a virtual machine. Real networking requires the privileged
helper installed by the installer. It is fail-closed for the selected egress;
stub mode remains offline.

See the [hardware capability matrix](docs/HARDWARE-CAPABILITIES.md) and [diagnostic commands](docs/DIAGNOSTIC.md). Do not copy browser
profiles, credentials, or game files directly between realms.

See the [AppSBX gap report](docs/APPSBX-GAP-REPORT.md) for historical limits and the [process and storage checks](docs/DIAGNOSTIC.md#process-listing) for operator instructions.

[Development roadmap](ROADMAP.md) · [Runtime and graphics measurements](docs/performance/p2/README.md) · [Isolation and sustained tests](docs/performance/p3/README.md) · [Offline startup optimization](docs/performance/mounts/README.md)
