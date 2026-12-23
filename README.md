# AppSBX

[How AppSBX works and remaining gaps](docs/APPSBX-REPORT.md) · [Desktop tour and screenshots](docs/desktop/README.md)

AppSBX downloads the official Ankama Launcher, then launches it in separate Linux sandbox
profiles. Each realm has its own private application state, persistent
identity, and explicitly selected network path. The launcher and downloaded
game payload are managed separately so downloaded Dofus files do not have to
be duplicated for every realm.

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

## Launcher 2 sign-in

When you launch a sandbox for the first time, AppSBX asks you to create
and confirm a **unique sandbox passphrase**. Use it again each time you
launch that instance. Keep it safe. Losing it can mean losing access to
saved sessions and guest accounts. Never reuse a Linux or account password.
The separate Linux network authorization dialog still uses your usual
system authentication.

Launcher 2 needs encrypted storage even to begin login. Each instance runs
a private D-Bus session and GNOME Keyring inside Bubblewrap. A host Zenity
dialog sends the dedicated passphrase through standard input. The guest
helper consumes it before starting Electron. The sandbox receives no host
keyring or desktop bus socket. Treat all programs in one sandbox as sharing
its unlocked keyring. The keyring persists under the instance home. No
change to your existing identity is required.

On Debian/Ubuntu, older installations may need `gnome-keyring`, `dbus`,
`libsecret-1-0` and `zenity`. The desktop launch path requires a display.
The Wi-Fi test reached the Google sign-in page in the private browser.
Completing authorization and returning through a `zaap:` link remain
unverified. Host protocol registration stays disabled.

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
