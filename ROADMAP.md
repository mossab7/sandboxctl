# AppSBX roadmap

Goal: lightweight, configurable per-application isolation and explicit operating-system testing with near-native performance. Bubblewrap remains the default. MicroVM and the gVisor evaluation are independent. Preserve real Linux process queries and never broaden device, filesystem or network access for speed. No mandatory simulator or experimental runtime dependency.

## 2026-12-22 milestone tracker

|Priority / task|Status|Dependencies|Progress|Acceptance criteria|Evidence or benchmark|Blocker / next check|
|---|---|---|---|---|---|---|
|P0 virtual lifecycles|Complete|Inventory, SystemFixture|Timed start, exit and usage events, service dependency validation and cumulative CPU accounting|Creation, termination, variable threads/RSS/CPU, validated service ordering and deterministic replay without workers|4 lifecycle tests and 11 fixture tests passed|Verified in P1|
|P0 runtime evaluation|Measured, keep separate|Rootless runsc, matched binaries|Isolated sibling evaluation, private homes, loopback-only compatibility checks|Measure headless, graphics, resource use and scaling with unchanged boundaries|Both runsc platforms passed headless widths 1/2/4/8, ~65 MiB peak at one instance|Hardware flag rejected. Software reached 612 vs 747 native FPS. No integration.|
|P0 reproducible baseline|Measured|Lifecycle runner and meter|Fixed catalog benchmark, explicit 4 MiB I/O phase and shuffled startup matrix|Cold/warm, steady CPU, graphics, RAM, filesystem and concurrency 1/2/4/8. Explain launch variability|8 vs 32 logical CPU profile medians 53 vs 108 ms through exit|Original runs lacked profile records. Exact attribution remains open.|
|P1 instance integration|Complete for offline fixture tests|P0 virtual lifecycle|Per-launch, read-only snapshot with automatic cleanup and separate application opt-in|Independent opt-in profiles, consistent time, real ps and procfs unchanged|Two profiles passed. Median paired cost +3.03 ms, maximum +21.12 ms. 16,112 traced bytes. Idle controller 0.0035%|Total memory and large-profile overhead unverified|
|P2 initialization and storage|Implemented|P0 baseline|Bounded key hashing, lazy system library lookup, existing immutable store retained|Demonstrate lower cost without mutable sharing|64 MiB key peak 67,113,402 → 267,377 bytes|No general launch speed claim|
|P2 graphics|Partial|Host driver support|Private software GLX now opt-in. EGL and GLES passed again|Hardware context and pixel verification with render-only policy|Fresh and warm Xvfb software readback passed. Host GLX stage 12 failure persists|No card-node expansion|
|P3 isolation and reliability|Offline checks completed|P0 and P1|Four directory handling failures fixed. Private guest probes and forced termination tests added|Negative mount, process, network and device tests, forced exits, cleanup, sustained parallel workloads|Eight jobs for 30 s, CPU 2.96 vs 2.84 native, EGL 972.55 vs 982 native per job|Live egress, long desktop soak and high startup variance remain open|

Proposed gates are at least 97% native CPU and 95% native graphics throughput, at most 5 MiB additional simulation memory, 20 ms additional startup and 0.5% idle CPU per instance. No per-entry OS processes. Record measured scope and unknowns. An unsupported interface or an incomplete run cannot count as a pass.

[Backend comparison and measurement limitations](docs/performance/gvisor/README.md) · [All widths](docs/performance/gvisor/TABLES.md)

[P0 performance baseline](docs/performance/fixed/README.md) · [Startup investigation](docs/performance/README.md#profile-controlled-startup-investigation)

P0 gate check: CPU passed all four fixed-profile widths. EGL reached 93.3% at two jobs, below 95%. Other EGL widths met the target in this run. Single batches do not establish sustained guarantees.

## Historical P1 checkpoint

Paused at user request. P0 was published as 714c5bc. P1 closes with the [offline guest tests and limitations](docs/SYSTEM-FIXTURE.md#p1-offline-guest-integration). The user subsequently resumed development. Preserve the independent experimental directory and the MicroVM repository. AppSBX has no required dependency on either project.

Final P1 regression run on 2026-12-22: 170 tests passed in 65.073 seconds.

## P2 milestone

[Measurements and limitations](docs/performance/p2/README.md). No relaxation of host device access. Accelerated desktop GLX remains unresolved.

P2 regression suite passed 174 tests in 63.897 seconds.

## P3 milestone

P2 was published as 1fcd516. See the [P3 audit and sustained results](docs/performance/p3/README.md) for measurement conditions and scope. The tests now reject a mismatched profile display, linked display directories and unsafe game mount components. Temporary display cleanup validates the parent and session before deletion. In the two-guest teardown check, the first termination released the guest child's lock without interrupting the other guest.

Remaining qualification work requires a supported hardware GLX setup, a dedicated live-egress test environment and repeated trials under controlled host load. Keep automatic hardware fallback disabled. Do not generalize short offline runs to production application workloads.

P3 regression suite passed all 181 tests in 166.269 seconds. Development paused at the P3 checkpoint.

## 2026-12-23 post-P3 qualification

Resumed from the P3 checkpoint. [Measurements and reproduction](docs/performance/recheck/README.md). Three startup meter tests passed. No runtime policy changes.

|Priority / task|Status|Dependencies|Progress|Acceptance criteria|Evidence or benchmark|Blocker / next check|
|---|---|---|---|---|---|---|
|P0 startup attribution|Timing split measured|Bubblewrap and C compiler|125 guest launches including warmups|Separate readiness from exit across catalog widths|Median ready 36.98–89.57 ms, tail 1.18–1.25 ms|Isolate setup costs under fixed host load. Historical cause unresolved|
|P2 two-job EGL|Target remains open|Render node and scope accounting|Four alternating pairs completed|At least 95% native|92.5–135.7%, three of four passed|Repeat with reserved GPU time and stable clocks|

### P0 fixed-profile attribution complete

The [paired experiment](docs/performance/mounts/README.md) held an offline profile fixed for 32 measured rounds. Adding 72 file mounts cost 50.17 ms versus 0.93 ms for one directory. P2 can now test grouping private files, counting preparation and verifying the read-only boundary. The historical profiles remain unknown.

### P2 offline startup optimization complete

|Priority / task|Status|Dependencies|Progress|Acceptance criteria|Evidence or benchmark|Blocker / next check|
|---|---|---|---|---|---|---|
|P2 offline CPU mounts|Implemented and verified|Fixed-profile attribution 2e7e58c, private temporary storage|One read-only CPU directory per offline execution, lifecycle and fixture runners updated|Lower median launch time including cleanup at every tested width, preserve file contents and isolation|[24 pairs per profile](docs/performance/mounts/README.md#paired-results), 8.63–70.18 ms saved. 186 tests passed in 73.016 s|SIGKILL of controller may leave temporary data. Real-network path unchanged. Desktop and controlled EGL qualification remain open.|

Two concurrent hardware EGL guests passed the grouped launch smoke test. The native headless runner also passed. The fixture test recorded +1.49 ms median across 21 pairs. These checks do not close the outstanding graphics throughput or large fixture memory targets.

### P3 network deployment readiness

Read-only check implemented using the installer manifest. Acceptance required identifying missing, linked, permission-mismatched and outdated files without invoking privileged code. Two new tests passed. The [diagnostic](docs/DIAGNOSTIC.md#network-installation-readiness) found the scope helper absent and the installed network helper different on 23 December. Live egress remains blocked pending a dedicated environment with the matching deployment. No host routes, helper files or policies changed.

### P1 and P2 qualification results

|Priority / task|Status|Dependencies|Progress|Acceptance criteria|Evidence or benchmark|Blocker / next check|
|---|---|---|---|---|---|---|
|P1 snapshot scale|Measured, partial|User scopes, offline wc guest|Five shuffled trials per size through 100,000 rows|Added 5 MiB and 20 ms budgets|[Scale results](docs/performance/qualification/README.md). At 1,000 rows +0.289 MiB and +15 ms, maximum size +18.629 MiB and +1,000 ms|Full export exceeds both at maximum size. Avoid eager expansion for summary consumers|
|P2 sustained two-job EGL|Measured, variable|Grouped execution and render node|Eight 15-second batches|95% native|[Paired results](docs/performance/qualification/README.md#two-job-hardware-egl). Median 98.3%, range 88.6–107.4%|Reserved GPU time unavailable. Hardware GLX still fails stage 12|

### P3 private display reconnect fix

The two-second regression failed before the fix. Both longer attempts returned status 31 on reconnect. The Xvfb wrapper now permits temporary gaps with zero clients and keeps TCP disabled. Two parallel offline guests each completed [120 reconnects and readbacks](docs/performance/qualification/reconnect.log) and verified private files. No user Xvfb process remained afterwards. [Reproduction](docs/DIAGNOSTIC.md#private-display-reconnects). This checks server lifetime and leaves a full game-session soak open.

### Desktop redesign and integration

Implemented in PySide6 with a bundled vector illustration, window-local themes, responsive navigation, sandbox management and asynchronous file-copy progress. Dependency and isolation requirements remain unchanged. Acceptance covered actual offscreen application windows, persisted theme and records, missing routes, search, launch dispatch, error recovery and storage progress. All 195 integrated tests passed in 95.246 seconds. The [desktop comparison](docs/desktop/README.md) contains screenshots, measurement conditions and results. Live authorization and the actual game session require the separate deployment checks described above.

### 23 December review checkpoint

[How AppSBX works, performance evidence and remaining gaps](docs/APPSBX-REPORT.md). The desktop landed in fc30991. The current review closes with partial results for maximum fixture size and sustained graphics. The live-network deployment, accelerated desktop and representative game session remain unverified. The default is still Bubblewrap. No MicroVM or gVisor integration was made.

## Online readiness and desktop acceleration

1. P0 hardware GLX. **Passed on Intel X11** after reproducing stage 12. The [hardware test](docs/DIAGNOSTIC.md#hardware-glx-on-x11) verified a direct accelerated context, two pixel readbacks and denial of primary device opens. Test other drivers separately.
2. P0 online isolation. Prevent routing collisions, validate live selection, protect the host and check rollback with a local network lab.
3. P1 deployment. Check helper versions, DNS, connectivity and teardown. Keep privileged live tests distinct from isolated lab results. Do not weaken routing or graphics policy for compatibility.

### P0 online isolation

Implemented routing tables 10200–10453, an explicit table handshake between controller and helper, collision checks, scoped cleanup and host-input filtering. The helper revalidates a selected gateway and drops host privileges to the invoking account. Old versions could select Linux tables 253–255 for profiles 53–55. Upgrade the helper and controller together. Do not use old cleanup commands for those profiles.

Six routing checks passed, including a disposable Linux namespace lab that ran profile 54 with real nftables, DNS, TCP, NAT, loss of the selected link, a spare interface and teardown. The lab substitutes only the host account transition because the test user namespace maps one UID. The full suite with host GLX enabled passed 202 tests. All three default installed helper files matched after deployment.

### P1 deployment and combined verification

Installed the controller and matching privileged helpers on the test host. The [combined diagnostic](docs/DIAGNOSTIC.md#live-selected-egress-verification) passed direct hardware GLX and pixel readbacks on Intel UHD Graphics 620 alongside real Wi-Fi DNS and verified TLS 1.3 to www.ankama.com. The namespace and virtual interface were removed. The installed Settings button reported GLX verified. All 204 tests passed in 103.797 seconds with the hardware GLX test enabled.

The live test used one disposable guest. Authentication, sustained gameplay, concurrent live sessions and other GPU drivers remain unverified. The disconnect and spare-route checks used private lab interfaces.

### Native desktop startup

Fixed Debian X11 startup after the installed Qt XCB plugin failed to load libxcb-cursor.so.0. The minimal and full apt plans include libxcb-cursor0. Host diagnostics check the shared library and a separate subprocess test loads the native XCB plugin when DISPLAY is available. Nine installer and six desktop tests passed. The installed appsbx-gui command opened a visible 1180 × 760 window on X11.

### Launcher 2 compatibility

The managed store accepts the new ankama-launcher-2 executable and creates a private hard link named zaap for existing launch commands. Verified selection and the managed digest on a 0.16.2.6425 AppImage. All 18 store tests passed, including source independence and rejection of a linked entrypoint. The new launcher was not executed. Sign-in and game compatibility remain unverified.

## 2026-12-23 — P0 Launcher 2 startup

Completed for the Linux 0.16.2 AppImage on Intel Iris, host X11 and Wi-Fi.
The launcher needs a parseable OS release, ANGLE with OpenGL in hardware mode
and the original AppImage for its update check. The managed import now keeps
a private snapshot alongside the extracted payload, mounted read-only. This
adds 458,050,336 bytes per managed version for the tested image.

Acceptance passed. A disposable CLI instance reached login selection. The
existing GUI profile opened a visible 1320×746 main window and retrieved login
providers. A clean AppImage import also passed. All 209 tests passed in
113.653 seconds with GLX enabled, including hardware pixel readback.
Remaining limitations include unavailable Electron safeStorage and unsupported
in-place updates. Account sign-in, game startup and offline startup remain
unverified with this build.

## 2026-12-23 — P0 Launcher 2 login initiation

Fixed the pending-login secure storage failure. Launcher 2 now starts an
instance-local D-Bus session without service activation and unlocks GNOME
Keyring in the private home. Requires D-Bus tools, GNOME Keyring, libsecret
and a desktop Zenity prompt. No host bus or host keyring mounts were added.

Acceptance passed for login initiation. The online disposable Wi-Fi test
used a test passphrase, encrypted pending state and reached the visible
Google Accounts page in private Chrome. Tested the masked confirmation
dialog separately on Xvfb. Wrong passphrase stopped the payload, and the
correct passphrase reopened the same keyring. All 212 tests passed in
98.690 seconds with GLX enabled. No startup cost comparison yet.
Guest account creation, provider return including custom scheme handling,
session restoration after successful sign-in and game launch remain unverified.

## 2026-12-23 — P0 GUI passphrase dialog

Fixed Zenity 3.44 rejecting a non-ASCII title under the GUI's C locale.
Exit 255 now reports a dialog error. Exit 1 still indicates cancellation.
Both regression checks failed before the change and passed afterward.
Verified creation, confirmation and unlock on the installed copy with
a disposable passphrase under Xvfb. All 214 tests passed in 96.110 seconds
with GLX enabled. Completing account authorization still requires user sign-in.

## 2026-12-23 — P0 automatic Launcher 2 key management

Implemented per-instance random passwords using the host Secret Service
through system Python and libsecret. A controller-only ID selects the entry.
The guest still uses its private bus and keyring. Legacy passwords migrate
after a normal successful exit. GUI deletion clears the matching entry
under the lifecycle lock. The installer now includes the Python bindings.

Acceptance passed on the installed desktop. Two disposable instances used
distinct entries, each unlocked twice inside Bubblewrap without prompting,
and deletion removed each entry. The full GLX-enabled suite passed all
215 tests in 95.887 seconds. Desktop keyring availability remains required.
No account sign-in or non-Debian distribution validation in this phase.

## 2026-12-23 — P0 Launcher 2 browser callback

Fixed the private browser handoff for Launcher 2. The generated helper
accepts the login callback as one quoted argument to the fixed guest
executable. The legacy helper remains web-only. No host registration.
Validated malformed-link rejection, a synthetic callback in private Xvfb
and successful live Google sign-in over Wi-Fi. All 216 tests passed with
GLX enabled in 141.898 seconds. Retro launch and account restore follow.
