> Resumed December 21, 2026. See [current measurements](README.md). The checkpoint below is historical.

# Paused at user request, 2026-12-19

No further runs until expressly resumed. Baseline commit c09ee8a. In-progress work is in each working tree. The previous full regression results predate these changes.

- AppSBX at ../sandboxctl has scripts/profile-runtime.py and docs/performance/preparation-before.jsonl. Shared artifact store not implemented yet. The new namespace adapter expects artifact_store, so implement and test that before invoking it. Preserve all existing local changes.
- MicroVM supports an extracted kernel tree, compact RAM and sustained phases in the working tree. Earlier trials and helper scripts are saved in results/lifecycle/checkpoint. Scratch directory /tmp/perf.EvJVmcfo holds images, extracted Debian kernel packages and traces. If lost, rebuild. Cloud kernel 6.1.0-59-cloud-amd64 extracted with dpkg-deb and depmod -b for CPU, installed 6.1.0-52-amd64 for graphics.
- The interrupted results/lifecycle/kvm-cpu.jsonl is partial. Preserve it and rerun to a fresh output name. No EGL campaign was started. Commands use python3 bench/lifecycle.py kvm IMAGE OUTPUT --compact (add --render /dev/dri/renderD128 for graphics). Native and namespace comparisons, optimization decisions, automated regression testing and documentation remain pending. Do not report incomplete runs as verified.
