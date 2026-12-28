# AppSBX 0.2.0rc1 release readiness

Local candidate for controlled desktop testing, based on 7292a97. The two
Host Services modes and native-only viewing are opt-in. No kernel changes,
extra privileged services or new writable host mounts are required. See
[Host Services](HOST-SERVICES.md) for permissions, commands and limitations.

## Desktop benchmark

Debian 12, kernel 6.1.0-52-amd64, Intel Core i5-8350U and Mesa UHD Graphics
620. The same compiled X11 program ran natively and through AppSBX's normal
hardware GLX launch plan in stub networking mode. Each trial required a direct
accelerated Mesa context, validated pixel colors and verified 128 UDP loopback
round trips. The program rendered 512 frames of 128 triangles at 640×360,
then sent 128 events to its own unmapped window and redrew after each event.
The test measures offscreen render/readback throughput and synthetic event
latency. It does not predict game frame rates or physical input latency.

One warm-up per configuration was excluded. Ten measured rounds rotated
the starting mode. The placeholder configuration used ten sleepers and the
broker watched one consenting driver process with state and CPU permission.
The workload did not query metadata, so every mode ran identical application
code. [Raw measurements](performance/rc1/desktop.jsonl) include warm-ups.

| Mode | Startup ms | Total CPU ms | Draw and event CPU ms | PSS MiB | Frames/s | Event p50 ms | Event p95 ms | UDP µs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Native | 181 | 369 | 160 | 61.9 | 1,903 | 1.00 | 1.17 | 6.91 |
| AppSBX disabled | 284 | 490 | 166 | 69.6 | 1,840 | 0.99 | 1.16 | 5.34 |
| Placeholders | 360 | 628 | 168 | 84.2 | 1,877 | 1.00 | 1.16 | 5.39 |
| Broker | 376 | 616 | 163 | 84.2 | 1,945 | 0.99 | 1.42 | 5.61 |
| Both | 360 | 638 | 171 | 84.5 | 1,875 | 1.00 | 2.83 | 5.39 |

Each cell is the median of trial results. Startup runs from dispatch through
first verified frame, excluding runtime preparation and initial helper build.
Total CPU is the dedicated cgroup v2 usage delta through exit, including driver
work, worker startup, sampling and teardown, excluding the external display
server. Counting only waited-for children missed nested guest work in a pilot.
Application CPU uses the process clock for drawing and the event loop. PSS
sums all descendants after the first frame, excluding the common driver.
Every sampled process was readable. The raw runs include RSS, which double
counts shared pages. Warm-up and first-use costs can be substantially higher.

### Performance findings

Both modes together added 76 ms startup, 148 ms whole-run CPU and 14.9 MiB PSS
over disabled AppSBX. Drawing and event CPU increased by about 5 ms. The
controller starts an isolated Python worker for registration and cleanup even
in placeholder-only mode. A separate import timing probe took about 95 ms
to load its module. The fixed cost is consistent with worker initialization.
Retaining that boundary preserves independent cleanup and credential handling.
The data do not support a meaningful improvement in GPU speed.

The slower event tail warrants further measurement. A [focused check](performance/rc1/latency.jsonl)
alternated five measured rounds with 1,024 events each. Median trial p95
was 1.61 ms disabled and 2.60 ms with both features. X11 event delivery p95
rose from 0.325 to 0.548 ms. Draw/readback p95 was 0.910 versus 0.917 ms.
Component percentiles cannot be added. Shared-host scheduling and display
load were uncontrolled, so the cause of the full difference is unresolved.
No scheduler, graphics or isolation policy was relaxed.

### Reproduction

Use a local hardware X11 session with GLX, Mesa, the X11 and GL development
headers, a C compiler, Bubblewrap, cgroup v2 and a systemd user session.
Run from the source directory. The benchmark uses temporary profiles.
The initial matrix predates the extra per-event split timestamps added to
investigate its tail. Reproduction includes those timestamps in both modes.

```bash
systemd-run --user --scope -q python3 scripts/benchmark-rc.py --rounds 10 > desktop.jsonl
systemd-run --user --scope -q python3 scripts/benchmark-rc.py --tail-check --rounds 5 > latency.jsonl
APPSBX_TEST_GLX=1 QT_QPA_PLATFORM=offscreen ~/.local/share/appsbx/app/.venv/bin/python -m unittest discover -v -s tests
```

## Integration and packaging checks

- An additional GTK 3 workload created a real window and entry widget on a
  private Xvfb display with both features enabled. It read pixels from its own
  window and saved text to the guest home. The driver verified the saved text.
- The network lab used actual Linux namespaces, DNS, TCP, NAT, policy routing
  and firewall rules. It checked failed egress, neighbour forwarding and
  teardown. The lab substitutes the account transition inside an unprivileged
  user namespace. No public endpoint or live Wi-Fi route was used.
- The candidate's three helper files passed the installed-files diagnostic
  when staged at their default paths on a private tmpfs in a user/mount
  namespace. **The existing host installation failed that diagnostic.**
  Its `/usr/libexec/appsbx-net-helper` and `/usr/libexec/network.py` differ
  from this checkout. That installation was left untouched.
- In a disposable home the candidate installed with a space in the state
  path, launched the Qt GUI offscreen, and passed installed dialog and
  guarded-launch tests. Explicit purge removed the test state and application.
- A separate disposable home started with commit `7292a97`, a generated
  profile and a custom state path. Upgrade rediscovered that path and loaded
  the same identity with no grants or viewer flag. SHA-256 checks of identity
  and guest test data matched before and after the upgrade and default
  uninstall. The active copy, managed backup and both launchers were removed.
  No conversion is required for older profiles.
- Both installer checks used Python 3.11 and PySide6 6.12.1. They skipped OS
  packages, root-helper installation and the proprietary launcher download.
  The tests used the candidate's packaged application code. Subsequent edits
  were confined to documentation and the private X11 test driver.
- A failed dependency upgrade restores the managed application backup in
  the tested failure path. This does not make system packages, launcher
  downloads, power loss or privileged helper replacement transactional.

## Release procedure and limits

Build locally from a clean committed checkout with `./scripts/build-release.sh`.
The script reads the Git tree and writes a versioned source archive and
checksum under `dist/`. Verify in that directory with
`sha256sum -c appsbx-0.2.0rc1-linux-x86_64.tar.gz.sha256`. Extract into a
fresh directory, review `./install.sh plan`, and close all sandboxes before
updating. For online use, install the controller and root helpers together
with `./install.sh --update --yes` and verify
`python3 -m appsbx.diagnostic --network-install` before launching a realm.
Default `./install.sh uninstall` keeps profile state. Only request
`--purge-state` to permanently discard it. Administrator-installed system
components have a separate lifecycle.

**The candidate is suitable for controlled RC evaluation.** Hold general distribution
until privileged online authorization, a real launcher and game session,
browser sign-in and target-distribution installation are verified. X11 remains
shared in host-display mode. Use the private display when input isolation is
required. No independent security audit, new soak, multi-GPU matrix, Wayland
performance test or live account migration was performed. The earlier
[hardening report](HOST-SERVICES-HARDENING.md) records its own test scope.

## Regression result

All 269 tests passed with hardware GLX enabled, with zero skips, in 126.040 s
from an extracted Git snapshot of `03c2e76`. The final documentation commit
does not change the tested code. An earlier run had one X11 driver failure
when Zenity closed before receiving key-up. The corrected test focuses the
dialog first and sends Escape through the private display keyboard. It passed
five consecutive focused runs before the complete passing run.
