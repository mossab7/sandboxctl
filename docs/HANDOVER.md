# Handover: launch reliability, host privacy and Retro visibility

28 December 2026 · base commit `c883381` · branch `launch-privacy-handover`

This report is for the next person or agent working on AppSBX. It covers what
changed on this branch, why, what was checked, and what is still open.

## Summary

- Sandboxes start on Ubuntu 24.04 and with system-wide IPv4 forwarding off.
- Programs in a sandbox no longer see the host username through process command
  lines, or through mounts when data is in the new default folder.
- Links open in a private copy of the host's default browser, not only Chrome.
- DOFUS Retro appears in the launcher when a sandbox reuses the shared game.
- The sandbox home is `/home/tmp` and its user is `tmp` (previously
  `/home/appsbx` and `appsbx`).

## What changed

| Area | Change | Main files |
|---|---|---|
| Syscall guard | The original process is now the broker and the payload runs in its child. Yama `ptrace_scope=1` allows the broker to write only to descendants. It adopts orphans, forwards signals and returns the payload's exit status. | `native/syscall_guard.c`, `appsbx/syscall_guard.py` |
| Host paths | Bubblewrap options go through a memfd with `--args FD`, so `/proc/1/cmdline` holds no host paths. The root helper validates the full command before it hides them. | `private_bwrap_arguments` in `appsbx/network.py`, `appsbx/runtime.py`, `appsbx/network_helper.py` |
| Data folder | The default is `/var/lib/appsbx/data`. Updates keep the folder already in use. | `appsbx/install.py` |
| IPv4 forwarding | Enabled only on the sandbox link and its egress interface. The table `appsbx_guard_<ifindex>` stops neighbours from routing through the computer. The old value returns when the last sandbox closes. | `_enable_forwarding`, `_release_forwarding` in `appsbx/network_helper.py` |
| Bubblewrap on Ubuntu 24.04 | The installer detects the AppArmor block and asks before it adds `/etc/apparmor.d/bwrap`. `--yes` does not answer this question. `--allow-bubblewrap` does. | `setup_bubblewrap` in `appsbx/install.py` |
| Checks | `./install.sh check` starts a test sandbox, builds and tries the guard, and looks for a browser. | `appsbx/install.py` |
| Browser | Chrome, Chromium, Brave, Edge, Vivaldi and Firefox, including some Snaps. Firefox uses a D-Bus daemon that exists only in the sandbox. | `appsbx/browser.py`, `appsbx/elf.py` |
| Retro visibility | See below. | `appsbx/app_store.py` |
| Sandbox home | See below. `BUNDLE_VERSION` is 52, so runtimes are rebuilt once. | `appsbx/runtime.py`, `appsbx/identity.py`, `appsbx/elf.py`, `appsbx/cli.py` |

### Retro was installed but not shown

AppSBX seeds a short placeholder as the launcher's display data for Retro. It
also seeded the current version hash next to it, so the launcher treated the
placeholder as up to date and never downloaded the real data.

The version is now seeded empty. `_expire_placeholder` repairs existing homes,
but only when the saved data is exactly the placeholder. Data that the launcher
downloaded is not touched.

### Moving to `/home/tmp`

The launcher and Firefox save absolute paths. `update_home_paths` rewrites the
known files in `HOME_PATH_RECORDS` at each launch and skips symlinks. The shared
game record gets its location from `SANDBOX_HOME`.

If the home changes again, update all of these together:

1. `SANDBOX_HOME` and `OLD_SANDBOX_HOME` in `appsbx/app_store.py`. The migration
   knows only one old path, so add the previous one instead of replacing it.
2. The literal paths in `runtime.py`, `identity.py`, `elf.py` and
   `network_helper.py`.
3. `BUNDLE_VERSION` in `appsbx/elf.py`.

## Before you run this branch

**Update the application and the root helper together.** The helper accepts only
one home path. An old helper rejects this branch, and the new helper rejects an
older checkout, with the message `privileged helper rejects writable mounts
outside approved private paths`. Close AppSBX and every sandbox, then run:

```bash
./install.sh --update --yes
```

The helper is three root-owned files: `/usr/libexec/appsbx-net-helper`,
`/usr/libexec/network.py` and `/usr/libexec/appsbx-scope.py`. They must match
`network_helper.py`, `network.py` and `resources.py` in the checkout.

## Verification

- **Automated:** all 246 tests ran on 28 December 2026 with no failures and 5
  skipped. `test_appsbx` exceeded a 100-second limit on a heavily loaded
  computer. It then passed when run by class.
- **Real launches on Ubuntu 24.04 with Wi-Fi:** the launcher and Retro ran with
  system-wide forwarding off. The previous forwarding value returned afterwards.
- **Two sandboxes at once:** each listed only its own processes and had its own
  network namespace. The host username did not appear in either process list.
- **Retro repair and home change:** checked in throwaway sandboxes with a copy of
  an affected install record, then in an existing sandbox.

Run the suite with a Python that has PySide6, for example the installed one:

```bash
QT_QPA_PLATFORM=offscreen ~/.local/share/appsbx/app/.venv/bin/python -m unittest discover -s tests
```

### Not verified

- The Bubblewrap installer question on a system that is really blocked. It was
  tried in a terminal with the block and `sudo` simulated.
- The converted paths in an existing Firefox profile.
- Chromium, Brave, Edge and Vivaldi in a real sandbox during this work.
- Distributions other than Ubuntu 24.04.

## Known gaps

Do not use AppSBX for software suspected to be harmful. In order of importance:

1. **Shared display.** `--display host` gives the sandbox the host X11 socket.
   A program could probably read keystrokes, capture other windows or control
   them. `--display xvfb-vnc` avoids this.
2. **Local network access.** The forward rules accept all traffic that leaves by
   the egress interface, including to the router and other local devices.
3. **No default limits.** The GUI does not set CPU, memory or task limits. The
   command line has `--cpu-percent`, `--memory-mib` and `--tasks`.
4. **Shared kernel.** Namespaces do not stop a kernel exploit. The seccomp filter
   only answers three calls and is not an allowlist.
5. **AppSBX is recognisable.** `/run/appsbx`, `/usr/lib/appsbx`, the `uname`
   release and `APPSBX_*` variables are visible inside. `uname` also reports a
   different release from `/proc/sys/kernel/osrelease`.
6. **Launcher only.** `_validate_app_root` requires an executable named `zaap`.

Older findings are in [APPSBX-GAP-REPORT.md](APPSBX-GAP-REPORT.md).

## Suggested next step

The owner wants an isolated environment for testing apps safely. This is a
proposal and is not approved or started: a "Test an app" mode that accepts any
AppDir or AppImage and uses

- a private display instead of the host X11 socket
- no network by default, and a block on private address ranges when it is on
- CPU, memory and task limits
- a home folder that is deleted on close.

For software that may be harmful, use a virtual machine with KVM instead.

## Working rules

- Keep the root helper small. It must validate every argument itself and never
  trust the calling process.
- Files in a sandbox home are controlled by the sandboxed program. Use the
  `_read`, `_publish` and `_directory` helpers, which do not follow symlinks.
- Never log or commit session keys, tokens, launcher logs or sandbox data.
- Ask the owner before you stop a running sandbox or delete a profile.
