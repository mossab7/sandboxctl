# AppSBX field report

23 December 2026 · Linux x86-64 · Bubblewrap backend

**AppSBX can run separate application sessions with private homes and real namespace isolation.** It is ready for the tested offline workflows. A full online launcher and game session remains unqualified on this machine. The installed networking components now match. A [combined online hardware test](DIAGNOSTIC.md#live-selected-egress-verification) passed over Wi-Fi with direct Intel GLX, DNS and certificate-verified TLS 1.3 to www.ankama.com.

## DOFUS Retro and Launcher 2 checks

With Launcher 2 version 0.16.2 on Wi-Fi, the main window opened and the login provider list loaded. The fresh instance created its private login keyring without a sandbox password prompt. No secure-storage failure appeared during startup.

| Check | Observed result |
|---|---|
| Private state | A test application saved a dummy Secret Service entry and a settings file. Both survived two restarts. A clone could read neither. |
| Game launch helper | A Linux test executable at the expected Retro path ran through `zaap-start` during the initial session, after reopening and in a second instance seeded from the snapshot. |
| Live account and game | The test reached the sign-in screen. Account restoration, downloading the official payload, updates and playing a character still require a signed-in test. |

**Compatibility limits.** Launcher 2 created `~/.config/zaap2`. The snapshot importer still expects game metadata under `~/.config/zaap/repositories/production/retro` and a game manifest and `dofus1electron` under `~/.config/Ankama/Retro` in the guest. A private download might work even if snapshot reuse fails. The importer checks file sizes and executable format without verifying a trusted publisher digest.

AppSBX prepares game libraries before startup. In the fixture, `grep` became available only after restarting with the game installed. If the first Play attempt fails, quit Launcher 2 normally and reopen the same instance. Audio output is disabled. Launcher 2 also reported a failure registering the `zaap:` scheme because desktop registration tools are absent. Whether the selected login method needs that callback remains unverified.

**Live acceptance check.** Sign in with Stay logged in enabled. Install Retro in the suggested location, launch it and enter a game session. Close the game and quit the launcher normally. Reopen that same instance and verify it restores the account, recognizes Play without downloading again and launches a second time. A new clone has its own login. Allow disk space for the download, extraction and a possible separate snapshot. Declared profile capacity does not reserve host storage.

## What happens when you click Launch

1. **Choose a sandbox.** The [desktop library](desktop/README.md) stores each sandbox under its own persistent key. Creating a sandbox records its display name and selected network path. Renaming keeps the key. Cloning starts with new private state. A shared-interface warning lets the user cancel. Two paths can still have the same public IP.
2. **Prepare the application.** The controller starts `sandboxctl run` with the selected instance, its identity directory, host display, graphics mode and enforced egress. The CLI validates the profile, prepares a dependency bundle and acquires the instance lock before execution. The launcher is staged in managed storage. A game snapshot can seed a writable private game directory via a reflink or a full copy. Updating the seed leaves existing installations intact.
3. **Build the guest view.** Bubblewrap creates separate user, PID, IPC, UTS, mount and cgroup views, drops capabilities, clears the inherited environment and mounts the application and selected runtime files read-only. The private home persists. Temporary storage and display choice are separate from the home. CPU profile files are grouped into a fresh read-only tree for offline execution.
4. **Apply the network and display policy.** Offline CLI runs use a private network namespace. The GUI requests the real-network path, where a privileged helper sets up the selected egress. The host desktop and render node provide real host services when enabled. Private Xvfb offers an offscreen alternative. A successful offscreen test does not establish desktop compatibility.
5. **Track the session.** The controller watches the child process, stores state and exposes its log. Stop requests termination, with escalation for a stuck launch. Instance recovery reconciles recorded state on reopening. Normal cleanup releases temporary resources. Removing a sandbox requires a separate confirmation.

## What a guest can observe

|Interface|What it represents|
|---|---|
|ps, /proc/PID and thread listings|Real tasks in the guest PID namespace. Listings include processes actually present, such as helpers or children. A test host process was excluded. No fabricated service processes appear.|
|Profile files and selected system-information interfaces|Configured values for supported paths. They can describe more cores, RAM or disk than the application can actually use.|
|Explicit test snapshot|A controlled offline application can read /run/appsbx/test-system.jsonl when opted in. One snapshot represents one supplied time. It can include service dependencies, task lifetimes and resource statistics. It does not run a service manager.|
|Resource limits|Optional cgroup v2 CPU, memory and task limits constrain actual use. A bounded home requires a separately provisioned volume. Profile values alone neither reserve storage nor enforce quotas.|
|GPU and kernel|Guest instructions and system calls use the host CPU and kernel. Accelerated graphics use a selected physical render device. The catalog cannot create a GPU, emulate arbitrary firmware or supply a separate guest kernel.|

See the [capability matrix](HARDWARE-CAPABILITIES.md), [process semantics](PROCESS-QUERIES.md) and [fixture contract](SYSTEM-FIXTURE.md). The [gVisor experiment](performance/gvisor/README.md) and independent MicroVM project remain outside the default launcher.

## Measured behavior

|Question|Result and scope|
|---|---|
|How much does the UI cost?|In five alternating runs per version with three sandboxes, median window construction through the first event pass fell from 1,262 to 741 ms. Desktop peak RSS increased from 74.87 to 82.61 MiB. [UI comparison](desktop/README.md)|
|How fast is offline startup?|Across 24 paired trials per profile, grouping CPU files reduced median launch-through-cleanup time by 8.63 to 70.18 ms. Median readiness was 44.16 ms for eight logical CPUs and 55.53 ms for 32. This measured a tiny prebuilt guest. [Startup results](performance/mounts/README.md)|
|Is compute near native?|A prior fixed-profile CPU workload reached 97.7% to 104.2% of native throughput at 1, 2, 4 and 8 jobs. Values over 100% are within run variability. [Baseline](performance/fixed/README.md)|
|Does graphics meet 95%?|Two simultaneous offscreen EGL jobs reached a median 98.3% across four 15-second pairs. Two pairs fell below 95%. The later GLX fix passed context and pixel checks. [Graphics evidence](performance/qualification/README.md)|
|What does simulation cost?|A 1,000-record export added 15.0 ms through exit and 0.289 MiB of peak scope memory by median. At 100,000 records these rose to about 1 second and 18.63 MiB. [Scale results](performance/qualification/README.md)|
|Does Xvfb survive idle gaps?|Two offline guests each passed 120 additional reconnects and pixel checks after fixing last-client termination. Both verified their private files. [Run log](performance/qualification/reconnect.log)|

## Open work, in priority order

|Priority|Gap|Completion check|
|---|---|---|
|P0 for online use|A single live guest passed. The disconnect test used isolated interfaces.|Qualify concurrent live instances, resource pressure and route changes on a dedicated network. The [installation check](DIAGNOSTIC.md#network-installation-readiness) alone cannot prove routing.|
|P1|Broader driver compatibility, graphics variance and complete desktop sessions.|Repeat the hardware test on other GPUs. Repeat with reserved GPU time. Exercise sign-in, updates and a sustained game session.|
|P1|Payload provenance and writable storage costs.|Establish authenticated publisher manifests covering every required payload before enabling digest enforcement. A local hash establishes file identity only. Test low-space update recovery with and without reflinks. [Digest inventory](APPSBX-GAP-REPORT.md#digest-inventory)|
|P1|Large full snapshots exceed the performance targets.|Use summary queries where possible. For consumers that need every record, evaluate a versioned streaming transport against the same accounting tests and memory limits. Preserve the explicit test interface.|
|P2|Recovery after controller death and deployment compatibility.|Test controller SIGKILL during copy and launch, verify no unrelated files are removed, and check orphaned private staging directories. Repeat the desktop tests on additional window managers and display scales.|

These are bounded functional checks. They do not establish resistance to all hostile applications. Keep the host controller and installation trusted. A shared kernel, desktop connection and GPU driver carry different risks from an independent guest kernel.

## Verification and next deployment decision

The initial desktop integration passed 195 tests with Qt offscreen. See the roadmap for the subsequent live-network and GLX results. They include disposable offline guests, a controlled host process exclusion check, private filesystem tests, GUI interaction and recovery tests. The UI review covered [before and after screenshots](desktop/README.md), both themes and compact navigation. No production credentials were used.

For the next online test, start with a dedicated machine whose helper installation matches the code. Confirm the chosen display mode and run the network and teardown checks before signing in. The [roadmap](../ROADMAP.md) tracks the unresolved qualifications. The [earlier gap report](APPSBX-GAP-REPORT.md) remains available for historical findings.
