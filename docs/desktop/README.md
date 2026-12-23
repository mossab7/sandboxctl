# AppSBX desktop

The PySide6 launcher now opens on the application library. Each row is a saved sandbox. The control on the right changes from Launch to Stop. The menu next to it opens details and logs, rename, clone or confirmed deletion. The left navigation collapses to accessible icons on narrow screens. The application uses an original bundled SVG panorama and vector icons. No remote assets or additional packages are required.

## Before and after

Both windows use the same three temporary sandbox names and the machine's discovered network path. They were rendered with Qt offscreen at 1180 × 760. These are actual application windows with disposable state. No live game or sign-in session was used.

|Before|After|
|---|---|
|[![Previous library](before/library.png)](before/library.png)|[![Redesigned library](after/library.png)](after/library.png)|
|[![Previous settings](before/settings.png)](before/settings.png)|[![Redesigned settings](after/settings.png)](after/settings.png)|

[Light theme](after/light.png) · [Compact layout at 760 × 540](after/compact.png)

## Workflows

|Area|Actions and behavior|
|---|---|
|Library|Choose New sandbox, enter a name and select a discovered route. Search, sort, change the route while stopped, launch, stop and manage each record. A missing network path disables launch. A duplicate interface triggers a confirmation.|
|Network|See available routes and active sandboxes. Periodic discovery handles network changes. A displayed route does not prove connectivity.|
|Activity|Inspect current states, errors, identity and runtime logs. This is a current view of saved records.|
|Settings|Choose hardware or software for subsequent launches in the current session. Test GLX explicitly. Select an AppDir or AppImage, prepare a game snapshot or launch a private update. A temporary worker runs storage copies while the dialog shows progress.|
|Appearance|The last theme is saved under the GUI state directory. A short fade runs on navigation. The compact sidebar retains tooltips and accessible names.|

The start and stop controller, selected-egress requirement and private browser remain in place. The desktop does not start synthetic processes. The regression checks for the Launch button stop at the controller boundary so they cannot prompt for privileges or start the game. Real disposable guest launches are covered separately by the runtime tests.

## Measuring the desktop

Run from the project root with the GUI environment active. This example exports only tracked baseline files. A live discovered network path is required to create temporary records. The measurement makes no connections through that path.

```bash
set -e
old=$(mktemp -d)
git archive cc70560 | tar -x -C "$old"
for i in 1 2 3 4 5; do
    order="before after"
    if (( i % 2 == 0 )); then order="after before"; fi
    for version in $order; do
        src=.
        if [[ $version == before ]]; then src=$old; fi
        python scripts/measure-desktop.py --source "$src" >>"$old/$version.jsonl"
    done
done
python scripts/measure-desktop.py --capture "$old/screens"
```

The timer starts just before MainWindow construction and ends after showing the window and processing the first events. It excludes imports, creating the application object, seeding the store and sandbox launch. Peak resident memory comes from the process high-water mark after 400 ms. Desktop composition, physical display latency and game memory are outside this measurement.

### Results on 23 December 2026

|Median across five launches|[Before](before/paired.jsonl)|[After](after/paired.jsonl)|
|---|---:|---:|
|Window construction through first event processing|1,262 ms|741 ms|
|Peak resident memory|74.87 MiB|82.61 MiB|

The new window reached the first event pass about 41% sooner on this host. It used about 7.74 MiB more peak memory for the desktop process. The old controller rewrote even unchanged records and repeated route discovery during construction. The new controller skips those writes and reuses the initial discovery result until the next scheduled refresh. Each version ran five times, alternating which ran first. Host load and filesystem sync costs varied. These results measure the complete window change, without isolating the contribution of individual optimizations.

The five new desktop tests exercise creation, missing routes, launch dispatch, search, theme storage, compact navigation, background copy recovery and unchanged-record handling. Run `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -p test_desktop.py`.
