# Local profile and isolation checks

Run from the repository root with Python 3.10 or newer.

```sh
python3 -m appsbx.diagnostic
python3 -m appsbx.diagnostic --profile /path/to/identity.json
python3 -m appsbx.diagnostic --isolation
```

The first command loads the bundled catalog. The second checks either a hardware JSON object or the hardware member of a saved identity. It uses the production schema and catalog validator, so it can share bugs with that validator. It does not check other identity fields. TOML launch profiles are unsupported as diagnostic inputs.

The isolation check uses the example profile and the normal stub runtime. It runs a local shell in two temporary guests. Only the first home contains a marker. The second guest must see no marker and the first must see no receipt from the second. The host checks both writes and verifies the marker content. Temporary homes are discarded. No game, account or external service is needed. Standard runtime dependencies including Bubblewrap and permission to create namespaces are required. A nonzero exit means the requested checks did not complete successfully. Investigate setup errors before concluding isolation failed.

## Process listing

Run `python3 -m appsbx.diagnostic --processes`. The disposable target starts a child and runs `ps aux`, `ps -ef` and a custom PID, parent, command and argument listing. The controller checks PID 1, the guest shell, its child, the listing tool and exclusion of a live host control with a random argument. The guest sees real PID namespace members, including Bubblewrap init and any guest display services. A small listing is normal. There is no host process allowlist. Bundles require procps and coreutils.

## Home capacity and cache

Use `sandboxctl run --home-max-mib 4096` with ordinary run arguments to require a home filesystem of at most 4096 MiB. An administrator must first provide a separate private mount at the identity's home directory. Use an empty, user-owned directory with mode 0700 and a stable dedicated ext4, XFS or bounded tmpfs filesystem. Never mount over existing data. A tmpfs home is volatile. Nested mounts, an ordinary directory or excess capacity abort launch. This checks a filesystem ceiling, does not provision quotas, and excludes shared stores, temporary workspace and runtime bundles. The administrator must keep the mount private and stable throughout use.

Run `./sandboxctl cache` for dependency storage and reclaimable bytes. Use `./sandboxctl cache --prune` to remove only unused dependency objects under the controller lock. Active hard links, generated helper builds, existing runtime bundles, application files and homes are retained.

## Limits

- This checks private home separation at the tested paths. It cannot certify the entire filesystem, network, device access or resistance to concurrent modifications.
- Hardware validation checks stored values. The default checks do not certify direct CPU instructions, firmware, device ioctls, sensors, kernel process metadata or timing. Existing runtime restrictions remain in force. No additional emulation interfaces are provided.
- Shared install metadata now uses selected fields when importing and seeding. Existing shared files and already populated homes are not scrubbed. Allowed strings and binary assets can still carry arbitrary content. The filter does not authenticate publisher data.
- Run the regression suite with `bash tests/run-tests.sh`. It includes malformed profile and cross-home metadata fixtures.

## Guest workload

Run `python3 -m appsbx.diagnostic --workload` with a C compiler, libX11 development files, Xvfb and normal runtime dependencies installed. Supply `--profile /path/to/identity.json` or a hardware JSON file to select the hardware record. Without a file the tool uses a randomly generated catalog record. Only the hardware section is used. The launch policy comes from profiles/example.toml. The tool uses disposable state, the normal stub network and a private Xvfb display. It never launches the game.

The host compiles native/workload.c. The guest runs up to 16 threads, one per configured logical CPU up to that cap. It fills and verifies up to 64 MiB, budgeting one MiB per 1024 configured MiB with a floor of one MiB per worker. It writes and rereads one KiB per 1024 configured disk MiB, capped at 1024 KiB. The host independently checks the file contents. The guest also draws a two-color pixmap and checks two pixels. The guest alarm covers 30 seconds after argument parsing, excluding bundle construction and display startup.

Guest status 2 indicates invalid workload bounds. Codes 10–13 indicate memory or thread failure, 20–23 indicate home or file failure, and 30 indicates X11 failure. Other launch failures may originate outside the guest. The CLI returns 1 for failed checks. Passing does not measure scheduling parallelism, memory or storage limits, accelerated graphics or sustained frame rates. See [the audit](VIRTUALIZATION-AUDIT.md).

## Optional resource controls

```sh
python3 -m appsbx.diagnostic --workload --cpu-percent 100 --memory-mib 512 --tasks 128
```

The same three flags work independently on `sandboxctl run --mode stub` before the application argument separator. A value of 100 percent allows one CPU worth of time. Memory is in MiB and tasks include threads and runtime helpers. Limits apply to the sandbox process tree, excluding host preparation and viewer processes. They require cgroup v2 and systemd-run with a reachable local user manager and delegated controllers. Real mode requires the updated root-installed networking helper and /usr/libexec/appsbx-scope.py from the same release. The caller's UID and primary GID must match the configured IDs. After joining the network namespace and dropping privileges, the child requests the scope. The verifier checks network namespace membership before and after systemd-run. The privileged cleanup process remains outside the limits. Older helpers reject the new option. The diagnostic requires workload mode alone when applying limits. Failure to create or verify the scope prevents guest execution. A dry run reports requested limits without testing delegation.

## Optional graphics tests

```sh
python3 -m appsbx.diagnostic --graphics egl
python3 -m appsbx.diagnostic --graphics glx
```

Each command uses one render node, compiles native/graphics_check.c in temporary storage and launches it in a disposable offline guest. Requires Mesa GBM, EGL, GL and X11 development files. EGL checks offscreen rendering with a matching DRM device and no host display socket. Only GLX opts into the existing host display policy. GLX checks a direct context and the Mesa acceleration query. Both read back two colors. Codes 10–14 cover X11/GLX, 20–27 cover GBM/EGL and 50–51 cover pixel mismatches. A missing extension may prevent verification. The GUI Test GLX button runs the second command. No automatic fallback is performed.

## Lightweight offscreen mode

Use `--display egl --gpu-mode hardware --mode stub` on a run command for a compatible offscreen application. The mode uses one validated render node, GLVND and the Mesa driver closure. There is no desktop display socket, Xauthority, private browser broker, X server or injected Chromium graphics flags. Native desktop GLX compatibility is a separate issue. Other display modes are unchanged.

A same-executable staging comparison on Intel i915 with iris measured 386.05 MiB allocated for the desktop bundle and 215.80 MiB for EGL, about 44% less. A single first build took 5.86 and 0.65 seconds respectively, with both cached lookups under 1 ms. These are single observations on a warm host filesystem. They exclude launching the application. The graphics driver closure still takes substantial space.

## Separate VM pilot

Run only on a trusted development host with installed QEMU. These tests do not install a VM backend or change the namespace launch path.

```sh
python3 scripts/check-vm.py tcg
python3 scripts/check-vm.py kvm
python3 scripts/check-vm.py kvm --render-node /dev/dri/renderD128
python3 scripts/check-vm.py kvm --render-node /dev/dri/renderD128 --boot 6.1.0-52-amd64
```

Use an accessible render node and an installed kernel release for the last two examples as applicable. Without --boot the script checks paused device initialization only. The boot pilot is specific to Debian amd64 with uncompressed virtio kernel modules, /usr/sbin/modprobe, cpio, a static C toolchain, Mesa virgl support and the graphics development files above. It assembles a temporary initramfs from trusted system components, launches a diskless offline guest and checks serial output for successful pixel readback. It needs several hundred MiB of temporary space. No host modules are loaded. See [capabilities and limitations](HARDWARE-CAPABILITIES.md).

See [process visibility and explicit simulation](PROCESS-ENVIRONMENT.md) for guest observations and fixture examples.

See the [system fixture and guest observations](SYSTEM-FIXTURE.md) for service, hardware and resource modeling.

## Private software GLX

Run `python3 -m appsbx.diagnostic --graphics xvfb-glx` for an offline Mesa software context on a private Xvfb screen. This checks direct rendering, verifies that the renderer reports software operation and reads back two colors. It needs Xvfb, Mesa swrast, GLX and the existing graphics probe build dependencies. It does not need a render node or a host display.

For a native X11 client in a supported AppDir, use `--mode stub --display xvfb --software-glx` on `sandboxctl run`. This option preserves the supplied client arguments, omits Electron-specific flags and leaves automatic browser staging off. A separate bundle key keeps the software driver out of strict hardware bundles. The option is incompatible with hardware mode, host displays, VNC and real networking. Xvfb is an offscreen display. The ordinary software option for Electron remains available separately.

## Network installation readiness

Run `python3 -m appsbx.diagnostic --network-install` to compare the three default installed files with the installer manifest in this checkout. This checks regular files, root ownership, exact modes and byte equality. It makes no network requests, runs no privileged commands and installs nothing. A mismatch indicates a deployment difference. A pass does not certify the checkout, authorization, live routing or teardown. Custom helper overrides are outside this check.

## Private display reconnects

Run `python3 -m appsbx.diagnostic --workload --soak-seconds 120`. The workload closes its only X11 connection and opens a new one each second. Every connection paints a pixmap and reads back two pixels. The optional duration is bounded at 600 seconds. The private Xvfb wrapper now keeps the display available between clients while the sandbox lives. Termination of the PID namespace ends the server. Only Xvfb bundles use the new cache key.

## Hardware GLX on X11

On the tested Intel X11 session, the X server provided a DRI3 descriptor whose device number referred to the primary adapter. GLX could not associate that number with the selected render device. Host X11 hardware mode now supplies matching PCI metadata and a read-only, nodev mount of the corresponding primary name for stat. The render node remains the only DRM device mounted with device access. No primary metadata mount is added to offscreen EGL or private Xvfb.

Run `python3 -m appsbx.diagnostic --graphics glx`. Stages 15–17 check the primary name, read-only and nodev flags, and denial of read, write and read/write opens. The GLX probe then requires a direct accelerated Mesa context and two pixel readbacks. This verifies device access by path. An authorized host X server can itself pass descriptors to clients and remains a separate trust boundary.

## Live selected-egress verification

The live test is opt-in. It uses the default installed privileged helper, profile slot 253 and a temporary application and home. If slot 253 is occupied the test refuses to take it over. Run from the current source tree or the installation directory. Replace wifi with an available egress name. The default terminal authorization backend is sudo. Set APPSBX_PRIVILEGE_BACKEND=pkexec for desktop authorization.

```bash
python3 -m appsbx.diagnostic --network-install
python3 -m appsbx.diagnostic --online wifi
python3 -m appsbx.diagnostic --online wifi --graphics glx
```

The probe resolves www.ankama.com using the private resolver, connects over IPv4 port 443 and verifies the certificate chain and hostname against the system CA bundle. It sends no HTTP request or account credentials. The combined command performs the direct hardware and pixel checks in the same guest before connecting. It requires a C compiler and OpenSSL development headers, plus the graphics prerequisites for GLX. The separate network-only test does not need a desktop. Codes 40–43 indicate DNS, TCP, CA loading and TLS failure respectively. A successful exit also checks that the guest namespace and host veth are gone.

On 23 December 2026 both modes passed over the selected Wi-Fi path. The combined run reported Mesa Intel UHD Graphics 620 (KBL GT2), two readbacks, denied primary opens, successful IPv4 DNS and verified TLS 1.3. No game session or sign-in was attempted.

### Failure testing without changing the desktop connection

Run `python3 -m unittest discover -s tests -p 'test_online*.py' -v`. The lab uses a temporary user, mount and network namespace with a private /run, a local DNS and TCP peer, and a spare interface. Actual packets traverse the helper's IPv4 routes and NAT. It drops the selected link, checks the spare path for attempted delivery to the test service, checks guest access to a listening host socket is blocked and verifies cleanup. A single mapped UID requires substituting the host credential transition in this lab. The live check exercises the installed authentication and privilege drop separately.

### Upgrade notes

Upgrade the controller and all three helper files together. Earlier versions assigned tables 253–255 to profile IDs 53–55. Do not run the old helper's launch or cleanup for those profiles. The new helper requires an explicit table handshake, checks for collisions before setup and uses tables 10200–10453. Cleanup matches the assigned source and policy and removes routes marked with protocol 199 in that profile's table. It does not migrate old orphan resources. A collision requires inspection before retrying. No changes to host forwarding settings are performed.
