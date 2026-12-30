# AppSBX changelog

## Unreleased

- **Process viewer** shows any running sandbox at once. The live viewing
  checkbox, which needed a save and a relaunch, is gone.
- **Host Services** has group buttons for network, operating system, sound and
  devices, desktop and D-Bus services. Each sets its whole group to Disabled,
  Placeholder or Metadata broker. Headings select a whole section.
- Suggested task names keep the last part of names like
  `org.freedesktop.login1`, which previously all became `org.freedesktop`.

## 0.2.0rc1 · 28 December 2026

Local release candidate based on 7292a97. Scope is frozen for integration testing.

- **Host Services** adds opt-in placeholder tasks and read-only host metadata
  grants to each sandbox. Existing profiles start with neither enabled.
- **Process viewer** separates guest tasks, simulated fixture rows, registered
  placeholders and authorized host records. Host records never receive guest
  PIDs. The existing fixture API remains available.
- **Broker** uses per-launch credentials, Unix peer and PID namespace checks,
  filtered responses and separate worker lifetimes. Only registered clients
  can issue requests. Permissions take effect at launch.
- **Installation** stages updates in a unique directory, restores the previous
  copy when virtual environment creation fails, quotes custom paths in the
  shell wrapper and isolates Python imports. Uninstallation removes the
  managed backup and preserves state unless explicitly purged.
- **Release tooling** archives committed source, emits a portable SHA-256
  checksum and includes the five-mode desktop benchmark.

Read [candidate validation and limitations](docs/RELEASE-CANDIDATE.md) before
deployment. No release has been published.
