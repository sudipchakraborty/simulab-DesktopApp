# SimuLab Desktop development ledger

## 2026-11-26 — Native desktop application

Status: completed and verified. Requested by the user: understand the browser application and create a fresh modular Python desktop simulator in this repository, document all substantive changes, and beep on completion.

### Source audit and decisions
- Read the frontend entry/workspace/editor/circuit contracts, component registry, AVR/S3 worker integration, and model host; parallel audits cover the engine and compiler/device models.
- The sibling frontend, engine and backend are independent repositories and remain source references. Product changes belong here.
- Use Python 3.13 + PySide6 native Widgets/Graphics View. No embedded browser or React runtime is used for the desktop interface.
- Preserve the existing genuine AVR8js and official Espressif WASM engines, including behavioral component models, in a locally bundled Node subprocess. Python owns UI, documents, editing, plugins and process supervision. This avoids an inaccurate reimplementation of the MCU instruction sets.
- Circuit schemas 1.0–1.4 and browser IDE workspace v1.0 are imported; new documents use circuit 1.4. Firmware and pairing secrets are excluded from saved documents.
- Performance is an engineering goal, not a blanket claim: native rendering and bounded/coalesced snapshots are measured; identical emulator code does not imply faster CPU execution than a browser.
- The user explicitly delegated design and execution; proceed with sensible defaults without approval checkpoints. Work directly in the requested fresh repository on a feature branch. No commit/push/deploy is requested.

### Work packages
1. Import portable catalogue, examples, board starters, real firmware and emulator assets with hashes/provenance/licenses; build standalone runtime bridge.
2. Implement Python domain/document validation, explicit netlists, bounded undo history and parameterized plugin registry.
3. Implement native canvas, component library/inspector, workspace/source editor, lifecycle, wired instruments and local persistence.
4. Add injected local compiler client, build progress/cancellation, target checks and artifact loading.
5. Verify actual firmware, editing/import/persistence/plugin behavior, GUI and packaging/launcher. Record commands, results and remaining limits here.

### Handoff
- This file is the durable project ledger. Root agent owns updates while parallel agents work in separate directories.
- Design and implementation details: `docs/superpowers/specs/2026-11-26-native-desktop-design.md` and `docs/superpowers/plans/2026-11-26-native-desktop.md`.
- Baseline: repository contained only README; clean `main`, initial commit `d73289b`. Python 3.13.3 and Node 24.13.0 available; no Qt or test dependencies preinstalled.

### Implemented and verified so far
- Created feature branch `feature/native-python-desktop`, a private `.venv`, native Python package/entry point and Windows setup/launch scripts. No source repository was changed outside this desktop repo.
- Imported 33 categorized component definitions (including virtual DEBUG/CONSOLE terminals), four board source starters, five browser-compatible workspaces, genuine compiled AVR/S3 firmware and official WASM. `scripts/import_browser.mjs` produces a standalone framework-free engine bundle and deterministic SHA-256/source-commit provenance; all license notices retained.
- `runtime/bridge.mjs` and `runtime/session.mjs` implement bounded JSON-lines transport, monotonic ownership, genuine AVR I2C/input/GPIO callback integration, S3 disk initialization, coalesced <=30Hz frames, UART, wired instruments, live device inputs and lifecycle. 14 runtime tests passed, including copied standalone package execution and actual S3 boot/GPIO/input.
- Qt-free `core` implements strict circuit/workspace parsing, explicit netlists/ERC, immutable group editing/junctions, atomic file persistence, deep-copy bounded undo history and a transactional trusted-local plugin registry with explicit engine aliases. 17 core tests passed; all packaged examples and the sample plug-in roundtrip.
- Compiler service is standalone in this repo, using a private ephemeral loopback host and memory-only token. It owns and cleans its Node/compiler descendants, forwards genuine progress, bounds/validates source and cancels stale results. 22 focused compiler tests passed. Real Uno builds: fresh-cache 33.718s; identical 0.402s (cached, same SHA-256); changed source 4.944s (not cached, different SHA-256).
- Native UI implements the Graphics View canvas, group edits, pin wiring, rotation, library/inspector, multifile syntax-highlighted C/C++ editor, portable files/recovery, real firmware lifecycle, wired UART/debugger and asynchronous compiler controls. Initial 4 UI tests are green after correcting search to prioritize matching component names over incidental description words.
- Additional native-process integration checks passed (4): actual wired AVR terminal and pause/reset, source edits preserving manual-image ownership, late compilation discarded after source changes, explicit manual takeover despite identical firmware filenames, and Stop preventing queued automatic start.
- Full suite before the additional native checks: `57 passed, 10 subtests passed` in 19.30s. Native window screenshot captured at `artifacts/native-uno.png` and inspected. Final suite/review/packaging and performance evidence are still pending.

### Integration review and actual native verification
- Ran independent UI and whole-application reviews (`docs/ui-review.md`, `docs/final-review.md`). Reproduced each finding before fixing it; added regression tests for target selection with custom source, deleting breakpoint-bearing files, unknown/high LED projection, exact junction coordinates, missing-runtime errors, and compiler startup during window closure.
- Final review exposed a genuine cross-window compiler source race: independent hosts shared a workspace/cache despite per-host busy flags. Fixed by creating exclusive per-host roots under the configured parent and cleaning only verified owned paths after descendants stop. Added deterministic concurrent-source, restart, startup-failure, sentinel and Windows junction escape regressions. Compiler focused run: 26 passed in 11.09s. Ruling: cache reuse lasts for one open host; restarting rebuilds, trading restart speed for strict source isolation and normal-close bounded retention. Abrupt process termination can leave a private cache directory for manual cleanup; normal close/startup-failure cleanup is verified.
- Fixed plugin aliases consistently across controller detection/profile/starter selection, native renderer, instrument selection and bare circuit import; saved custom kinds remain intact. Core/alias/UI focused run: 30 passed and 10 subtests.
- Native custom-source smoke (`scripts/verify_native.py`) passed: actual new Uno source compiled to firmware, wired UART emitted its unique marker, paused AVR exposed real registers (640001 cycles, PC byte 422), reset/restart and source roundtrip worked. Then official S3 MicroPython booted and wired console set/read GPIO4 (`NATIVE S3 GPIO 1`). First compile-to-UART 26.945s, 11 numeric progress observations; Qt heartbeat continued (499 ticks, max observed gap 274.24ms). No physical board was used.
- Added maximum/realtime execution modes. Maximum yields bounded CPU slices without the browser worker's fixed 10ms sleep; realtime pacing uses actual emulator time, never invented CPU progress. Runtime focused speed suite: 18 passed, 2 subtests.
- Actual three-sample equivalent Uno benchmark measured native maximum 11.11M cycles/s versus browser worker 7.02M cycles/s (1.58x this workload); native max pause median 13.7ms and 23.6Hz frames. Both remained below realtime under concurrent load. Reproducible script starts/stops only its own temporary Vite/Chromium; sibling sources stayed clean. This is a workload-specific throughput result, not a universal application speed claim.
- Native scene benchmark identified redundant cached-item invalidation. Avoiding unchanged state/pin repaints reduced stable 1000-part projection median from about 291ms to 1.95ms; first changed frame still reached 189ms. Scene load about 422ms; startup to Qt about 0.99s. Source imports spanning large coordinates now expand scene bounds. Native final screenshot inspected at `artifacts/native-uno-final.png`.
- Added README, architecture/migration/testing guides, Doxygen configuration and reproducible wheel/Windows-folder packaging scripts. Initial wheel and executable build succeeded. Final post-review rebuild and fresh packaged-launch checks are next.

### Final delivery and verification
- Full final suite: `.venv\Scripts\python.exe -m pytest -q` → **79 passed, 12 subtests passed in 24.81s**. Actual output retained in `artifacts/final-tests.log`. Python `compileall`, Node bridge/session/compiler-host syntax checks, and tracked whitespace checks passed.
- Post-review real native smoke passed again: **14.173s** compile-to-unique-UART output with 9 numeric progress observations; actual AVR pause/debug at 960002 cycles/PC byte 482; reset/restart and portable source save; actual S3 console GPIO4 high/readback. Qt heartbeat 257 ticks, max observed gap 194.97ms. All software-only.
- Repeated comparable engine benchmark under the final load: native maximum **14.08M cycles/s**, browser worker **8.31M cycles/s**, about **1.70x** for this equivalent Uno workload. Median native pause 6.08ms and 25.57Hz frames. Earlier run was 1.58x; variation demonstrates machine-load limits. The comparison excludes GUI/cold startup and is not a universal speed claim. Evidence: `artifacts/engine-benchmark.json`.
- Rebuilt final wheel `dist/simulab_desktop-0.1.0-py3-none-any.whl` and Windows folder `dist/SimuLabDesktop/SimuLabDesktop.exe` (about 124MB including Python/Qt/assets). Frozen GUI smoke opened an S3 workspace, captured `artifacts/frozen-native.png`, and exited **0**. Inspected the frozen native screenshot. Frozen package contains the new `pacing.mjs` and standalone compiler/runtime/resources.
- Executed both actual engines directly from the frozen package: AVR UART at 500000 cycles and S3 MicroPython boot at 21198801 cycles; evidence `artifacts/frozen-runtime-validation.json`. No source/sibling imports required by these engines.
- All review findings resolved with regression coverage; see `docs/REVIEW_RESOLUTIONS.md`. Doxygen-compatible comments/configuration are supplied; Doxygen is not installed on this machine, so HTML generation was not run.
- Verified frontend, engine and backend Git porcelain status independently: all clean/unchanged. Desktop work remains local and uncommitted on `feature/native-python-desktop` from initial `d73289b`; no merge/push/deployment or physical upload was requested/performed.
- Run by double-clicking `SimuLab-Desktop.cmd` or `dist/SimuLabDesktop/SimuLabDesktop.exe`. Source setup/launch/build commands and Node/optional toolchain requirements are documented in README. Keep the executable's whole folder together.
- Remaining intentional boundaries: Python/Qt host with real JS/WASM MCU engines in Node; native schematic graphics; local documents instead of browser account/billing; no physical upload, full SPICE or unsupported MCU/source-debug features. Custom plugin files must be supplied when reopening their documents. Compiler cache is private to each open host and rebuilds after restart; abnormal termination can leave a private directory.
- Completion beep command succeeded (two tones); physical audibility was not independently verified.

## 2026-11-26 - Launched desktop app
- Started dist/SimuLabDesktop/SimuLabDesktop.exe for requested interactive use. Initial hidden launch produced no visible window; stopped only the owned hidden PID 51448 and relaunched visibly. Verified nonzero main window handle and Responding=True (PID 51708); title: Untitled circuit — SimuLab Desktop. No source changes or simulation started.

- Corrected Run-Desktop.ps1 to launch the interactive pythonw/Qt application with WindowStyle Normal. Hidden startup suppressed the main window; pythonw already avoids a console. Existing visible desktop PID 51708 remains open and responding.

## 2026-11-26 - Repository publication verification
- User explicitly authorized checking, committing and pushing the new desktop repository. Verified origin is https://github.com/sudipchakraborty/simulab-DesktopApp.git and its default branch is main. The remote was still at initial d73289b before this release; publication uses a normal fast-forward from that commit.
- Fresh release gate: 79 tests and 12 subtests passed in 29.77s; Python compileall, Node bridge/compiler-host syntax and Python wheel build passed. The interactive app was left running.
- Staged source, tests, documentation, scripts, intentional genuine firmware/WASM and upstream license/provenance files only. Excluded .venv, .runtime, .local, .env/secrets, build, dist, artifacts and logs. Independent read-only publication review found no standalone runtime or credential blocker; clarified optional browser benchmark prerequisites.
- Added .gitattributes to preserve all imported resource/compiler bytes and original CRLF in pinned fixtures/notices; normal source uses explicit line endings. Trimmed only extra EOF blank lines in two adapter modules. Staged whitespace verification is clean; firmware/compiler provenance hashes are checked against staged Git blobs.
- Release destination is origin/main; final commit/remote hash and clean ahead/behind verification are reported to the user and recorded in the workspace-level progress ledger after pushing. Windows binaries remain locally built/ignored and can be reproduced with Build-Desktop.ps1.

## 2026-12-01 — Component footprint editor

- Added **Create Footprint** to the main toolbar and Tools menu. The editor starts with the selected circuit component when it has physical pins. Its catalog supplies hardware components and physical pins, including those from loaded plugins.
- Footprints support plated through-hole pads, front-side SMD pads, round non-plated mounting holes, and an optional centered rectangular body. The editor displays a live millimeter preview and lets users bind numbered pads to named SimuLab pins. Verify physical geometry against the exact component datasheet before using it in a board.
- Save editable `.simulab-footprint.json` files with pin mappings or export `.kicad_mod` geometry for use in a KiCad footprint library. The default local working folder is `%LOCALAPPDATA%\SimuLabDesktop\footprints`. The reusable `simulab_desktop.footprints` package has no Qt or application dependencies and accepts caller-supplied paths and optional pin IDs. PCB placement, routing, and manufacturing checks are a later workflow.
- New pads start at distinct provisional positions. Save and export validate duplicate numbers, coincident pad and hole centers, drill geometry, and supplied pin IDs. KiCad exports use six decimal places for millimeter coordinates. Full copper clearance checks belong to PCB design-rule checking.
- Verified **87 tests and 12 subtests** with the Windows Qt backend. The native toolbar test exercised selecting an LED, creating and mapping pads, saving and reopening the footprint, and exporting to KiCad. Inspected the Windows editor and toolbar at compact sizes. KiCad 10.0.8 parsed and rendered a mixed through-hole, SMD, and mounting-hole footprint. The updated source launcher opened a responsive window.

## 2026-12-01 — Simulation component editor

- Added **Component Editor** to the main toolbar and Tools menu. Pick a built-in simulation model, name the reusable part, choose a symbol body width, color, and shape, then label, move, or reorder the pins. The preview and placed component use the same canvas renderer. Editable defaults are model-specific.
- **Save to Library** makes the part available in Components for normal drag-and-drop and wiring. Design definitions are versioned JSON files under `%LOCALAPPDATA%\SimuLabDesktop\components`. They load before workspace recovery and project opening. Copy the matching design file to another desktop installation when transferring a workspace that uses it.
- The reusable `simulab_desktop.components` package takes a caller-supplied directory and registry. A saved ID keeps its original electrical model and pin identities. Existing placed parts retain their saved parameter values. Editing a symbol refreshes the visible parts and wire endpoints with the current firmware session intact.
- The preview offers Fit, Ctrl+wheel zoom, and ordinary wheel scrolling. Defaults fixed by the bundled engine are read-only. Library writes are atomic and reject overwrites when another editor has changed the same file.
- Verified **98 tests and 12 subtests** on Windows. The end-to-end test created a custom LED through the toolbar, placed and wired it in an Uno circuit, observed it light under real simulated AVR firmware, edited its symbol during a paused session, and reopened its saved workspace. All 32 built-in templates saved and reloaded. Inspected compact native previews for the custom LED and Arduino Mega, and verified that the updated source launcher opened a responsive window.

## 2026-12-01 — PCB design workspace

- **PCB Design** is available on the main toolbar and in Tools. **Update PCB from Simulation** reuses named-pin connectivity from the active simulation. It accepts reviewed KiCad footprint suggestions, a KiCad library ID, an external `.kicad_mod`, or a SimuLab footprint with pin mappings. The workspace prompts before removing placed parts that disappeared from the circuit.
- The PCB project saves assignments and initial board settings in `.simulab-pcb.json` beside the editable `.kicad_pcb`. Open an existing project or board. Save As copies the board and any matching KiCad project and rule files. Keep source footprint files available when sharing a project intended for future simulation updates.
- SimuLab uses the installed KiCad 10 PCB Editor for footprint placement, routing, vias, copper zones, stackup, design rules, and 3D. The adapter preserves unaffected placement and routing, rejects updates that would invalidate affected copper, and coordinates saved project revisions across editor instances. `SIMULAB_KICAD_BIN` can select a custom local KiCad binary directory. The Windows build includes the local board worker source for KiCad’s Python interpreter.
- The native workspace shows a zoomable KiCad layer plot and provides Print Preview, Print, vector PDF export, DRC, Gerbers, and Excellon drill files. Paper, orientation, color, mirroring, and actual-size or fit-to-page settings apply to the selected plot layers. Initial component placement supplies a starting layout for routing and design review.
- Verified **115 tests and 12 subtests** on Windows. KiCad 10.0.8 synchronized Uno and Nano examples and a custom SimuLab footprint, retained routing and placement on unchanged updates, and ran DRC and fabrication exports. The native toolbar test generated an editable board and exported a PDF. Inspected the native workspace and vector layout, including a roughly 100 mm outline on a landscape A4 page at actual size. The print action completed through a PDF-backed device. The frozen desktop launched and its bundled worker read a real four-footprint KiCad board.

## 2026-12-01 — Built-in PCB footprint catalog

- Added a KiCad footprint and full physical pin map for each of the 28 built-in hardware entries. The additional WS2812B strip profile brings the library to 29 footprints. The junction, serial monitor, debugger, voltmeter, and ammeter serve simulation functions. Authored components can reuse a catalog choice when the original model and physical pin set match.
- Direct entries cover reference packages and the Uno, Nano, and Mega carrier or shield geometry. Connector entries provide explicit wiring interfaces for off-board devices and variant-dependent modules, including the YD-ESP32-S3 P1/P2 harness. The manifest records the wiring order and package assumptions. Review the actual part, mating connector, and ratings before fabrication.
- PCB Design adds **Use Catalog Footprint** or **Use Connector** for selected parts, and the **Footprint Library** menu can fill unassigned parts after connector confirmation or export a complete KiCad `.pretty` collection. Bulk assignment preserves existing choices and exclusions. Multi-pixel WS2812B instances use the strip profile. PCB net extraction keeps both permanent tactile-switch pin pairs independent of the simulated pressed state.
- Exported `artifacts/SimuLab-PCB-Footprint-Library.zip` with all 29 KiCad footprint files, the `pin-maps.json` manifest, fit and wiring notes, and KiCad stock geometry attribution. The same export can be produced from the PCB workspace.
- Verified **120 tests and 12 subtests** on Windows. KiCad 10.0.8 accepted every mapped pad in both the exported collection and the in-app catalog on separate 29-footprint test boards. The direct catalog board rendered as SVG. The native workspace displayed and applied the motor connector mapping through the PCB Design button. The archive passed CRC validation, and the updated source launcher opened a responsive window.

## 2026-12-01 — Workspace menu

- Added **Workspace** beside **File**. Moved New, Open, Save, Save As, circuit JSON export, canvas PNG export, and the Open example submenu. **File → Exit** remains available. Updated the README menu path.
- Verified menu placement and shortcut bindings in native Qt, opened the Uno Blink example through the moved submenu, and saved its workspace with Ctrl+S. All 12 desktop UI tests passed.
- Added the toolbar’s **New**, **Open**, and **Save** commands to **File**. File, Workspace, and the toolbar share one Qt action per command. Verified that Ctrl+S opens the save dialog once and writes the workspace, and reran all 12 desktop UI tests.
- Moved **New**, **Open**, and **Save** to **File** exclusively by removing the Workspace menu and toolbar duplicates. Verified placement, the standard keyboard shortcuts, and saving with Ctrl+S in native Qt. All 12 desktop UI tests passed.
- Moved the **Open example** submenu from **Workspace** to **File** and renamed it **Example**. Updated the README. Verified every bundled entry was listed and opened Uno Blink through the new submenu. All 12 desktop UI tests passed.

## 2026-12-01 — Canvas simulation controls and floating code editor

- Placed Build, Run code, Pause, Stop, and Reset directly below the Hardware canvas. The contextual Start or Resume image command appears in the same bar when a manual firmware image is loaded.
- Replaced the side-by-side editor with a movable, resizable Code Editor window. **View → Code Editor** reopens it. The layout restores the window and its visibility through the existing settings, and the obsolete splitter sizes are discarded on save.
- Verified Ctrl+S with the floating editor focused, reopening through View, and restoration of the window's bounds and visibility. Started and paused real AVR firmware from the moved controls and inspected both native windows. All 121 tests and 12 subtests passed.

## 2026-12-01 — Service menu

- Added a top-level **Service** menu between Tools and Simulation and moved the **PCB Design**, **Component Editor**, and **Create Footprint** commands into it. Updated the README and moved the three workflow tests to their new entry points.
- Verified the native menu opens Create Footprint with the selected component. All 13 desktop UI tests passed. Both integration tests passed, including real AVR execution through a component opened from Service and KiCad PCB creation and PDF export through PCB Design.

## 2026-12-01 — Detached Code Editor, sheets, and named ports

- Removed the top workspace toolbar. **Simulation → Compiler target** selects the build profile, and the status bar reports the firmware source. The simulation controls stay below Hardware.
- The right-side **Properties** tab contains **Apply parameters**. Click **Code** to open the modeless Code Editor, or drag its tab to position the separate window. **View → Code Editor** reopens it. The app saves the window's geometry and visibility.
- Right-button drag pans the active sheet. A stationary right-click opens the context menu. Wheel zoom and middle-button or Space drag remain available. **View → Fit sheet** shows the page and its artwork.
- Use **+** to add a sheet and **Sheet settings** to rename or resize it. A workspace supports up to 64 sheets. The default page is 1200 × 800 canvas units. Earlier drawings open on an implicit first sheet. Changing tabs or editing sheet dimensions preserves the loaded firmware session.
- Use **Input Port**, **Output Port**, or **Bidirectional Port** from **Components → Connection**. Connect each one to a local pin and set the same case-sensitive **Net name** to link the pins. Direction labels describe the intended flow. An empty name leaves a port unassigned. Shared nets feed real MCU execution and PCB synchronization, where logical ports require no footprint.
- Native workspaces retain sheet and port metadata. Browser circuit export arranges occupied sheets on a single canvas and represents shared nets with explicit junctions. The catalog's custom-kind requirements still apply.
- Verified **137 tests and 12 subtests** on Windows. Native tests exercised right-drag and stationary right-click, moving and reopening the separate editor, Ctrl+S in the editor, and restoring layout. An Arduino Uno drove an LED on a second saved and reopened sheet through two named nets using real AVR firmware. The suite also verified PCB pad connectivity and legacy circuit export. Inspected the native sheet layout and opened the updated app through the source launcher.

## 2026-12-01 — Component shortcut bar and electrical variants

- Added category menus below the main menu. Choose a model and click its location on the active sheet. Esc cancels placement. The sidebar and shortcut bar share catalog categories and refresh together when a plugin or component design is added.
- Added red, blue, green, and orange LED presets and grouped the existing WS2812B with them. Added rectangular and zigzag resistors with fractional resistance values. The canvas draws schematic symbols, using real LED state and decoded WS2812B color during simulation.
- Added SPST, SPDT, DPDT, push-to-on, and toggle switches. Latching switches change position on double-click. Hold the push-to-on cap to close the circuit. Its released state is saved in files. Changeover contacts move together and live switch positions follow the running simulation across sheets.
- Added 5 V SPDT and DPDT bare relays and a 12 V SPST normally open bare relay. The 5 V driver module remains available. The **Power** category includes an ideal, ground-referenced 0.1–24 V DC supply. The native runtime uses the existing circuit solver and genuine MCU engine. Native workspace files retain all new kinds. Browser circuit export supports portable aliases and reports any desktop-only models.
- Added 15 PCB profiles. Reference choices include Sanyou SRD and Omron G5V-2 relays, C&K switches, through-hole LEDs, and a shared axial resistor package. The driver module and ideal supply use connector profiles. PCB mapping keeps switch and relay contacts on independent nets. A relay edited away from the reference coil is skipped during bulk assignment and remains available for individual review.
- Refreshed `artifacts/SimuLab-PCB-Footprint-Library.zip` with 44 footprint files and pin maps. KiCad 10.0.8 accepted all 44 mapped packages on a catalog board and a separate board created from the exported files. Both boards rendered as SVG. The archive passed its CRC check.
- Verified **150 tests and 12 subtests** on Windows. Real AVR execution checked latching and momentary input, both DPDT switch and relay poles, and the 12 V SPST relay energizing at 12 V and staying open at 5 V. An independently compiled AVR program drove a WS2812B to `#7021d0` with zero decode errors. Inspected the native category bar and symbols and verified that the updated source launcher opened a responsive window.

## 2026-12-01 — Live DC circuits without firmware

- Reproduced the reported DC supply, zigzag resistor, green LED, and push-to-on loop. Previously the button moved but the LED state depended on a loaded microcontroller image.
- Added an automatic live preview for supported controllerless circuits containing a DC supply. The isolated Node worker uses the existing circuit solver. Hold and release use the electrical switch state while leaving the saved momentary switch released. The status bar shows **Live DC** for these circuits.
- The preview covers steady-state resistors, LEDs, switches, relays and DC meters. Microcontroller projects continue through their existing firmware pipeline.
- Verified **158 tests and 12 subtests** on Windows. A real mouse press on the native button lit the LED in the 5 V, 220 Ω circuit, and releasing it turned the LED off. Reversed LED polarity stayed dark. The running MCU and cross-sheet tests passed, and the source launcher opened a responsive window.

## 2026-12-01 — File menu

- Arranged **File** as New, Open, Import, Recent, Example, Save, Save As, and Exit. New, Open, Save and Save As retain their shortcuts in the main window and the detached code editor.
- Import opens supported SimuLab workspace and circuit JSON as an unsaved copy. Save prompts for that copy's destination. Example uses the same copy behavior for bundled projects.
- Recent keeps up to ten successful opens and saves in the app's local data directory, newest first. It hides missing files and uses the standard unsaved-work prompt when opening a recent file.
- Verified the Windows menu order, all eight commands, the keyboard shortcuts, Recent across windows, and saving imported JSON without changing the source. The full rerun passed **166 tests and 12 subtests** after the existing DC mouse test was made to wait for its initial preview. Opened the updated desktop and verified it was responsive.

## 2026-12-01 — Schematic tools, IDE, support, and themes

- Added **Lead length** to Properties for components with physical terminals. It extends the schematic leads in canvas units and moves attached wire endpoints with them. The default value of zero keeps prior terminal positions. Native workspaces retain lead length separately from PCB dimensions.
- **Edit → Wire routing** offers Straight, 90° bends, and 45° bends, with 90° bends as the default. It changes new routes and any selected wires. The drawing, routing preview, and junction tool use the same path geometry. Geometry-only edits preserve the active simulation.
- Added the floating **Connection Tools** palette with IN(I), OUT(O), BI(B), 5V, 12V, GND, and VCC. Named rail symbols share their matching net across sheets and take their voltage from connected circuit sources. The palette saves its visibility and position. **View → Theme** applies Dark, Light, or High Contrast to the workspace, schematic and editor.
- The detached Code Editor is maximizable. Its file explorer supports adding, renaming, and removing files. It offers offline C/C++ and Arduino suggestions from built-in names and project files. Build, Run, and Stop use the real compiler and emulator. The IDE shows build status and actual compiler output.
- **Support → Submit support report** accepts report details and selected attachments and writes a ZIP in the app's local `support-reports` directory.
- Verified **178 tests and 12 subtests** on Windows. Native checks covered palette placement, saved preferences, all themes, the maximized IDE and completion, routing and junctions, and support attachments. The real compile-and-run smoke passed for Uno, and the ESP32-S3 console drove simulated GPIO. An active AVR session stayed running through lead-length and routing edits. Opened the updated source app and verified a responsive Windows window.

## 2026-12-01 — Fit Canvas

- Fit the complete active sheet and its artwork after the main window's first layout, including when opening an older single-sheet workspace. The fit runs once at startup, and opening a workspace fits its canvas.
- Renamed the full-sheet View and canvas context-menu command to **Fit Canvas**. It is available with Ctrl+0. **Fit circuit** gives a closer view of the components.
- Verified **27 focused tests** on Windows, including startup with a saved circuit whose artwork extends beyond the sheet, refitting from View after zooming in, and native firmware and DC workflows. Opened the updated source app and verified its window was responsive.

## 2026-12-02 — Component catalog, PCB, Editor and oscilloscope

- Checked the installed Desktop catalog and kept the existing DS3231, HX711, DC motor, stepper, PWM servo, relay module, 5 V bare relay, resistor base model and adjustable DC supply. Desktop is the SimuLab app with the PCB workspace.
- Registered 55 new definitions in `resources/desktop-catalog.json`. The registry and Node runtime read the same pin definitions. Native workspaces retain named terminals and parameters. Browser export maps fixed resistor presets to the portable resistor and reports native-only kinds.
- Added HD44780-compatible 16×2 and 16×4 parallel LCDs, both seven-segment polarities, DS1307, PCF8574T, interactive matrix keypad, I²S amplifier/microphone/speaker, speaker and active buzzer, FAT16 microSD, LM35, HUB75E P1.5, HUB12 P10, CD4094, MAX485 module and chip, BC548/BC557 and 220 Ω, 470 Ω and 1 kΩ presets. Passive additions include 2–10 screw terminals, 2–20 Relimate-style connectors, test pin and separate Ø40 mm and Ø4 mm mounting holes.
- Kept Qt drawing, the registry, models and AVR peripheral adapters independent. `runtime/native-parts.mjs` binds the installed model definitions to real circuit voltages and named nets. AVR firmware reaches new I²C parts through TWI and microSD/HUB12 through mode-0 SPI. Uno A0, Nano A7 and Mega A15 firmware read a connected LM35 at 25 °C as 51 counts with the 5 V AVCC reference and 128 counts with a wired 2 V reference. The microSD card keeps writes across reset within one runtime session.
- Added **Editor** with the internal Arduino Code Editor and external source-copy launchers for Arduino IDE and VS Code with PlatformIO. The current source and selected supported board configuration go into a new folder. The external editor owns later edits to its copy. A real Arduino CLI compile verified the exported Uno project. The GUI launch depends on the installed editor. The ESP32-S3 simulator requires a merged flash BIN.
- The right-click controller command selects Intel HEX for AVR and merged BIN for ESP32-S3. It loads through the existing manual firmware session and the **Start image** action. The current simulator runs one controller per circuit. A right-click native test loaded an actual AVR HEX and exercised the matrix keypad without replacing the running firmware session.
- Added **Tools → Oscilloscope** with two probes, time and voltage scales, Hold and Clear. It consumes actual AVR GPIO cycle transitions or circuit/S3 samples. Unknown levels leave gaps. Verified native Uno D13 and LED terminal traces and genuine S3 GPIO4 and terminal samples. Narrow pulses can be missed by sampled sources.
- Expanded the PCB footprint library to 99 profiles, preserving all 44 prior profile IDs. KiCad checked the installed profiles and the ZIP archive at `artifacts/SimuLab-PCB-Footprint-Library.zip`. Catalog metadata records the package or connector reference. Bare parts have physical package profiles. Vendor-dependent displays, modules and panels have harness or reference geometry. Relimate-style connectors use Molex SL 2.54 mm as the documented reference. PCB also supports independent unconnected NPTH-only mechanical geometry and duplicate pads on a common seven-segment net.
- Compiled AVR firmware verified four-bit LCD initialization, all LCD rows and DDRAM readback, DS1307 time/RAM transactions and PCF8574T address and GPIO. Hardware SPI tests exercised raw sector write/read and missing MISO. A fresh Uno sketch using official Arduino SD 1.3.0 wrote, reopened and verified a 14-byte file through the FAT16 model. The debug UART emitted `SD_ROUNDTRIP_OK`. Inspected the native catalog and oscilloscope in Qt on Windows.
- The MAX98357A profile is an I²S amplifier. The separate reference microphone generates a test tone. Audio reports signal values and decoded PCM. Host playback is outside the behavioral model. The panel references are 64×64 HUB75E at 1/32 scan and 32×16 Freetronics-style monochrome HUB12 at 1/4 scan. The linear circuit model approximates transistor switching and does not model physical audio, I²S capture or vendor panel timings on ESP32-S3. ESP32-S3 external bus and timing hooks remain limited. PCB fit depends on the selected physical part.
- Model references include the [MAX98357A datasheet](https://www.analog.com/en/products/max98357a.html), [DS1307 documentation](https://www.analog.com/en/products/ds1307.html), [PCF8574 datasheet](https://www.nxp.com/docs/en/data-sheet/PCF8574_PCF8574A.pdf), [Freetronics HUB12 reference driver](https://github.com/freetronics/DMD) and [Arduino SD 1.3.0](https://github.com/arduino-libraries/SD/releases/tag/1.3.0).
- Final Windows verification used `.venv\Scripts\python.exe -m pytest -q --maxfail=3 -p no:faulthandler` with the offscreen Qt platform. The full pass had 210 passing cases and 12 subtests. Its resistor-palette assertion still expected the earlier list, so it was updated to require all three presets and passed in a fresh 20-test UI and parts run. A separate 17-test firmware, model and oscilloscope run passed. The exact native KiCad workflow passed, including editable board synchronization, preview and PDF.
- `Build-Desktop.ps1` and the final wheel build passed. Compared packaged resources byte-for-byte with current source. Ran the frozen Windows UI on a saved catalog example, verified its screenshot and exit status, and ran genuine AVR firmware against only the frozen runtime files. The LM35 projected 0.25 V. Arduino IDE GUI and a complete PlatformIO build could not be verified on this host. The Arduino CLI compile, external project generation and launcher tests passed.

## 2026-12-02 — Opened updated SimuLab Desktop

- Started the packaged Windows app visibly. Verified that its main window was open and responding. Left the app running.

## 2026-12-02 — Single-row menu bar

- Moved the component category shortcuts and More to the main menu bar after Help. The canvas area now starts directly below the menu. Kept the seven wiring commands and Junction together under the rightmost **Wiring** heading. Placement still uses the existing click-to-place flow.
- Removed the floating palette and its View toggle. Older panel layouts and wiring settings still restore, and obsolete floating-palette settings are removed when saving the layout.
- Verified 49 native tests across the focused and surrounding workflow runs. Checked the menu at 1000 px in all three themes. Captured and visually checked the menu bar and Wiring popup at 1031 px. Opened the updated source app with a copied local profile to preserve the existing packaged session. The new window was responsive.

## 2026-12-02 — Floating component preview

- Added a modeless preview for a single canvas selection and for component library selection. It stays near the workspace, keeps editing focus on the canvas, and can be moved or resized. Clicking the same component again reopens a closed preview. The preview hides when a canvas selection clears or becomes a group, and when switching sheets or projects.
- Extracted a shared read-only symbol view for the floating preview and Component Editor. It draws catalog-defined schematic symbols, including pins, saved rotation and lead lengths, and fits the complete drawing. Ctrl+wheel zooms the preview.
- Verified 41 native tests spanning selection, rendering, editor, layout and firmware workflows. Rendered all 110 installed catalog symbols, checked the floating Uno preview on Windows, and verified the updated source window was responsive. It uses an isolated profile copied from the prior menu preview session.

## 2026-12-02 — Pointer previews and canvas edge controls

- Component previews open beside an actual click in the canvas or component library. The decorated preview flips at screen edges. Programmatic selections and drags do not open it. Property edits refresh the current visible symbol in place.
- Added midpoint arrows for Components and Properties. Both docks hide independently and return their space to the canvas. Hover along a hidden side’s canvas edge to reveal its arrow. View toggles and saved layout state remain available.
- Verified 31 Windows Qt tests across previews, dock hover and restoration, editor, fitting, sheets and controls. The native preview opened 12 logical pixels from the click. Captured and inspected the pointer preview and full-width canvas with a revealed restore arrow.

## 2026-12-02 — ESP32 compilation and merged flash loading

- Added persistent, SHA-256-validated ESP32 core archives for Arduino CLI 1.5. The board profile and current toolchain fingerprint gate reuse. The compiler copies the core into a private workspace, then rebuilds and links edited sketches. Custom GCC response flags use isolated builds. Compiler job count tracks CPU and free memory. A toolchain change invalidates the archive and any unstamped private build output.
- Batched toolchain scanning and preserved the original fingerprint on unchanged inputs and after a preserved-time source edit. Noisy Windows watchers now require matching complete snapshots before permitting reuse.
- Measured the final code on Windows using Arduino CLI 1.5.1 and ESP32 core 3.3.8. An isolated benchmark used a genuine existing S3 core archive after its installed toolchain fingerprint matched. A restarted compiler host rebuilt and linked the changed GPIO4 sketch in 72.610 s. An exact repeat took 0.298 s and returned the same 4,194,304 bytes. The old cold run reported 60% at 619.5 s and was stopped after about 748 s without a merged image. These cold and warm observations are separate. Production populates its cache from its own successful builds. Classic ESP32 elapsed time was not timed.
- The real benchmark found that a 4 MiB merged flash image exceeded V8's regular-expression stack. Replaced that validation with bounded base64 format and size checks and exercised a real padded image in the runtime regression. Booted the final benchmark BIN (SHA-256 `6900d49641077dc01a89ca467838d6c70264c04ab6476792a15935c1ab81165b`) in the ESP32-S3 WASM emulator. Observed GPIO4 high and low and both expected UART messages.
- Verified 44 Python compiler/runtime cases and 2 subtests, 5 Node cache cases, 10 compiler resource hashes, and Git whitespace. Opened the updated source app in a copied workspace and verified its window responded.

## 2026-12-02 — PCB window, wire branches, and canvas controls

- Added the native Windows maximize and restore control to **Service → PCB Design**. The modeless PCB window keeps its main-window owner.
- Wire taps use the visible route. Double-click a wire or choose **Add junction here** to insert a node. Drag from a wire to a pin or another wire, click a pin then a wire, or choose **Start branch here**. Explicit connections reuse existing endpoints, retain the route's bends, and commit as one undoable edit. Crossing wires remain electrically independent until joined. Native JSON keeps the bend offset where needed. Runtime and browser projections receive the electrical connectivity.
- The right dock contains **Properties**. **Editor → Internal Code Editor** and **View → Code Editor** open the detached editor with the current source. Both dock edge controls remain available.
- Reduced the bottom compiler progress bar to a 3-pixel line. The tooltip, status bar, accessibility description and detached editor show the build stage and reported percentage.
- Verified 78 Windows Qt tests and 10 subtests, including PCB maximize and restore, KiCad board synchronization and PDF export. A native pin-to-wire click test lit a simulated LED with the DC solver. Undo extinguished it and Redo restored it. Inspected the native branch and progress-line captures in `artifacts/`.
- Opened the updated source app in a new profile copied from the last canvas preview. Verified the restored ESP32-S3 lab window had a Windows handle and responded.

## 2026-12-02 — Reuse the ESP32 core across Desktop profiles

- The saved GPIO4 workspace in the slow-build report matched `esp32s3-gpio4.json` and selected the standard `esp32s3` profile. The preview's private compiler directory had no reusable archive. A prior cold build on the same ESP32 toolchain spent over ten minutes before finishing the core, beyond the old GUI limit.
- Decoupled the per-user ESP32 core archive from private profile build state. The host checks the shared archive first. A previous profile archive can seed the shared cache after a successful build with unchanged inputs. Current source, working directories and exact firmware outputs stay private to each host. Archive keys and SHA-256 checks still validate the board and installed toolchain.
- The GUI allows up to 20 minutes for a genuinely cold compile and identifies verified core reuse in the build log. Exact firmware reuse is reported separately. The timeout change gives a first build time to complete. True cold compile time remains toolchain- and machine-dependent.
- Validated and copied the earlier genuine ESP32-S3 benchmark's 3,385,236-byte Arduino core into the per-user archive for this Windows installation. The current Arduino CLI 1.5.1 / ESP32 3.3.8 fingerprint and the archive SHA-256 matched. SimuLab source does not automatically search separate benchmark profiles.
- Timed the native Build action in a new Windows app profile on the same GPIO4 source as the saved workspace. The first build restored the shared core and finished in 443.013 s wall time (409.834 s reported by the compiler service). The unchanged same-session repeat took 13.481 s with exact-cache reuse. Both produced the same 4 MiB merged image, SHA-256 `7e975f3634301a2563a35b97cf2d85a0f85a40db33ecab108fb8791e765ae7be`. The real ESP32-S3 emulator booted the image, toggled GPIO4 high and low, and produced both UART messages.
- Observed separate Arduino GCC preprocessing passes and the subsequent sketch compile. The remaining wall time was machine-dependent. The earlier 72.610 s warm timing used a different sketch and run conditions. The new measurement is a warm-core run. It is separate from the old incomplete cold observation.
- Verified 28 Python compiler tests, five Node core-cache tests, five Qt editor/progress tests and all 10 compiler resource hashes. Reopened the updated source app on the existing lab profile and confirmed its native window was responsive.

## 2026-12-02 — PCB window controls, simulation update, and KiCad import

- Added the native Minimize control to PCB Workspace. **Service → PCB Design** restores the existing modeless window. Maximize and its previous state are retained.
- Reproduced the saved YD ESP32-S3 GPIO4 lab failing at `YD1: Choose a footprint.` The physical P1/P2 harness was known to the catalog and required confirmation. **Update PCB from Simulation** now offers the identified connector for unresolved off-board parts and proceeds with the normal save, sync, and preview after the user accepts. Custom bindings and excluded parts remain in place. Unknown assignments continue to require an explicit footprint and map.
- Reproduced the exact saved workspace with real KiCad 10 and the native Update action in a temporary location. Generated and previewed an editable board with five footprints. The YD harness carries GPIO4 on pad 7 and GPIO5 on pad 9. In a separate sync check, an unchanged update preserved the board byte-for-byte. A label edit retained placement, rotation, UUID and manual copper. An edit conflicting with routed copper was rejected without altering the board.
- **Footprint Library** imports a KiCad `.pretty` folder or one `.kicad_mod` file. A Qt-free importer uses the KiCad reader to validate the staged files and list electrical pad numbers, then stores immutable byte-for-byte copies below the app profile. Use **Assign Imported Footprint** to select a saved copy and map the pins explicitly. Moving the source library leaves assigned copies usable. External 3D model files remain referenced by their existing paths.
- Imported 67 stock resistor footprints and 278 pin-header footprints through the real KiCad adapter. Verified a copied SMD footprint on a generated board, including a deliberately swapped pin mapping connected to the expected LED net.
- Passed 54 focused tests on the Windows Qt platform, including real KiCad board synchronization, library import, preview, PDF, DRC and fabrication-export paths. The Windows system-menu commands verified both title-bar controls and restoration of the same maximized PCB window. Reopened the updated source app on the existing GPIO4 lab and confirmed its main window responded.

## 2026-12-02 — Shared Component and Footprint Editors

- **Service → Component Editor** and **Service → Create Footprint** open one modeless native window. Component editing is on the left and footprint editing is on the right, with an initially balanced adjustable divider. Each menu command focuses its pane. The selected schematic part seeds both panes when it has a physical footprint definition.
- Extracted parameterized `ComponentEditorPanel` and `FootprintEditorPanel` widgets and retained the standalone dialog APIs. Both panels keep their own draft, validation and save commands. The shared window checks both drafts when closing. Saving a component refreshes the footprint catalog while retaining the active footprint and its pad mapping.
- Added native Minimize and Maximize buttons. Either Service command restores the existing window, including its previous maximized state. Compact controls and independent preview areas fit the live Windows desktop at 150% scaling with equal initial 612-pixel panes.
- Passed 43 focused tests on native Windows Qt, including component save, genuine simulation, footprint save and KiCad export, and both Service commands. Checked the native caption flags and system commands, verified keyboard focus on restore, and inspected a capture showing the LED symbol and two physical pads together. Opened the updated app in a copied GPIO4 profile while the prior session remained open.

## 2026-12-02 — Model Development menu

- Reduced **Service** to one direct action, **Model Development**. It opens or restores the shared Component Editor and Footprint Editor window. The action focuses the component pane when opened.
- Moved **PCB Design** to **Tools** and kept its board workflow available there.
- Passed 21 focused Windows Qt tests covering the menu contents, saved editor drafts, component simulation, and real KiCad board generation and PDF export. Opened a responsive source app in a new copy of the current GPIO4 profile.

## 2026-12-02 — Model Development footprint previews, mapping, and editing

- The right-hand pane follows accepted selections in the left Component Editor. It loads the locally assigned footprint first, then the matching catalog footprint. It displays the actual KiCad top view or editable SimuLab geometry. Selection changes protect the current native footprint draft, and background results for earlier selections cannot replace the current preview. Verified KiCad previews are cached by source content.
- **Update Mapping** validates simulator pins against physical pad numbers and saves the selected package and pin map as a per-component default for PCB Design. The PCB planner still checks for conflicts between wired nets. Explicit PCB instance assignments and connector confirmation retain precedence. Local associations are versioned sidecars under `footprint-assignments/`, separate from circuit JSON. Opened external KiCad footprints are kept as verified local copies when assigned.
- Edit saved component designs directly. Built-in components can be selected and modified as local variants, preserving the original simulation model and pin IDs. The active footprint catalog refreshes when a component is saved.
- The native footprint UI edits geometry and saves local files. **Edit Pads** supports position, size and angle changes for supported KiCad pad shapes, writes a separate native KiCad footprint, and preserves other KiCad geometry and metadata. **New** and **Open** select another physical design for the current component. Complex KiCad padstacks retain their genuine preview and mapping.
- Verified the LED package and the 44-pin YD ESP32-S3 connector on the Windows desktop. The real PCB workflow used a changed LED pin mapping and a moved pad from the saved KiCad copy. The original footprint file bytes were unchanged.
- Passed 57 focused Windows Qt tests on the final source. Verified component selection, canceled switches preserving drafts, native and KiCad footprint saves, real PCB preview and generation, and existing PCB assignments. The updated source app was opened in a copied GPIO4 profile and responded.

## 2026-12-02 — Component appearance, physical behavior, and PCB geometry

- **Model Development → Appearance** edits schematic body, outline, terminal and label colors, outline and terminal widths, and the default lead length. The same design draws the preview and the simulation canvas. **Edit Wire Appearance** applies a color and line width to one or more selected wires, with undo support. Wire splits inherit the original style and visual changes preserve the active firmware session.
- **Simulation Parameters** presents the settings implemented by the selected simulation model, using labels and units. Placed parts can override them in Properties. LED variants expose emitted color, forward voltage, forward resistance, and minimum visible current. The reusable piecewise-linear model drives DC preview and the Uno and ESP32-S3 firmware runtimes. The minimum visible current controls the light state while the circuit solver determines the current. The model covers forward conduction. LED reverse breakdown and temperature are outside its current scope. Keep non-default LED electrical values in native Desktop workspaces.
- **Footprint Editor** edits supported pad types, shapes, sizes, drills, positions, angles, and paired X/Y pitch and edge gap. Native footprints also edit the fabrication outline stroke width. **Preview Colors** persists display colors independently of manufacturing geometry. In **Edit Pads**, the KiCad worker preserves untouched geometry and metadata, writes a separate footprint copy, and clears mapping entries only for pad numbers that disappear. Edit complex KiCad padstacks in KiCad Footprint Editor.
- **Tools → PCB Design → Routing Defaults** saves preferred track width and copper clearance in the board's KiCad Default net class for new routing. The save preserves other classes, checks board minima, and detects concurrent project changes.
- Passed 118 focused Windows Qt tests and two subtests. Real Uno firmware drove 12 mA and real ESP32-S3 firmware drove 5.2 mA with configured LED parameters. The KiCad CLI measured a 0.2500 mm separation and reported the configured 0.3400 mm clearance. Generated a real PCB using the edited package while retaining the unaffected pad mapping. Verified the Edit Pads dialog fits at 150% Windows scaling.
- Verified the Appearance tab and Preview Colors dialog at 150% Windows scaling. Opened the updated source app in a copied GPIO4 profile and confirmed the window responded.

## 2026-12-03 - Started SimuLab Desktop

- Ran `Run-Desktop.ps1` from the Desktop repository. Windows showed a responsive SimuLab Desktop window with the restored YD ESP32-S3 GPIO4 lab. This was a startup check.

## 2026-12-03 - Made component appearance and footprint pads directly editable

- **Service → Model Development** opens the left Component Editor on **Appearance**. Symbol width and shape sit under the live preview. Colors, stroke widths, and lead length are available in the same panel. The preview updates while typing stroke and lead values. Saved changes use the existing component library and local variant files.
- The right native Footprint Editor now keeps pad selection beside its primary geometry controls. Round pads show **Diameter**, other shapes show **Width** and **Height**, and mechanical holes expose their hole diameter. The pad controls retain type, shape, drill, position, spacing, and mapping. **Pad Settings** reveals the focused controls even with a short pane.
- Stock and imported KiCad footprints expose **Edit Pads** above the preview. **Save Copy** retains the source file and the mappings for surviving pad numbers. Changing the selected component is paused until the edited copy and its mapping finish saving. Complex KiCad padstacks continue to use KiCad's footprint editor.
- Passed 72 Windows Qt tests covering the two editor panes, saved component styles, footprint geometry and mappings, real KiCad save and PCB generation, and component simulation. The Windows run printed a COM diagnostic and exited successfully. Checked the visible Appearance controls and both the round and rectangular LED pad fields on Windows.
- Aligned the first pad settings row with the top of the scroll area to keep Type and Diameter fully visible at the shortest split height. Reran all six footprint editor tests on both the Windows and offscreen Qt platforms after this adjustment.

## 2026-12-03 - Launched the updated Desktop app

- Started the current source with `Run-Desktop.ps1` after the Model Development changes. The Windows main window responded and restored the YD ESP32-S3 GPIO4 lab.

## 2026-12-03 - Resizable schematic symbols and the common-cathode RGB LED

- **Service → Model Development → Appearance** adds independent schematic width and height in canvas units. **Auto** sizes height for the pin layout. **No body** removes the default enclosure, title, and glyph. **Pins** can place the model's stable terminals on any edge.
- **Edit Drawing** opens a draft surface for lines, rectangles, ellipses, and triangles. Draw or move shapes with the mouse, select or delete individual shapes, configure stroke and fill, and apply or cancel the draft. Geometry scales with the symbol size. The shared renderer uses the same artwork in the editor and the schematic. Existing library files retain their original appearance.
- Added the editable **RGB LED (common cathode)** template based on the reference image. It draws three independent diodes and a shared cathode. The model uses real `R`, `G`, `B`, and `K` terminals and the existing forward-conduction solver. `K` is labeled GND and follows its connected net. The forward voltage, resistance, and brightness threshold are configurable. The native model requires a package-specific footprint and pad assignment for PCB generation.
- Checked the main editor and drawing dialog on Windows at 150% scaling. A real Uno run blinked only the green channel. Verified that the common cathode floats when disconnected, follows a 1 V bias when attached, and can be measured by the native oscilloscope. Tested that deleting a shape during a drag leaves the next shape in place.
- Passed 71 final Windows tests across the editor, symbol data and rendering, native DC and firmware, palette menus, and the PCB workflows. Verified that PCB generation requires the package mapping and uses the supplied four-pad mapping with a diode designator. The Windows menu geometry passed on the native Qt platform after the offscreen run reported a geometry difference.

## 2026-12-03 - Restored access to the drawing controls in the live app

- The active Windows process started before the Symbol Drawing changes. Saved a separate copy of the GPIO4 workspace in the local **Recovery Backups** folder, verified it matched the recovery file, closed the older app normally, and launched the latest source in the default profile. The same circuit reopened with four components and five wires.
- A blank drawing now starts with **Line** selected. The dialog shows how to draw, move, and delete shapes, and the selected-shape action is labeled **Delete Shape**. Passed 37 focused tests. In the live Windows window, drew a line, changed its stroke width, and deleted it. Left **Edit Drawing** open on the empty draft.

## 2026-12-03 - Started SimuLab Desktop for local use

- Launched the current source through `Run-Desktop.ps1`. Windows showed a responsive main window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-04 - Redesigned symbol and footprint editing

- **Service → Model Development → Edit Drawing** opens a tool palette, a gridded canvas, an object list, and a properties inspector. The standard arrow stays visible while drawing and selecting. Shapes support exact point coordinates, drag handles, drawing order, duplicate, delete, and undo and redo. Added editable polylines, polygons, and text to the shared artwork model and renderer. **Apply Drawing** updates the component draft.
- **Pins** exposes an exact position along each edge with an automatic option. Symbol previews and placed components use the same geometry helper. Electrical IDs remain stable, and older library files use their existing automatic positions. The editor detects two terminals placed at the same point.
- Native footprints support pad selection and movement on a millimetre grid, with optional 0.5 mm snapping, a pad inspector, outline controls, and undo and redo. Duplicate creates a new pad number without copying the source pad's pin assignment.
- The **Edit Pads** dialog for KiCad footprints shows a pad list, editable pads over the footprint outlines, and the original KiCad plot. Move, resize, add, and remove standard pads. **Duplicate Geometry** uses the selected dimensions with default fabrication layers for a new pad. **Save Copy** writes through KiCad, preserves the source footprint and existing destination files, and retains mappings for surviving pad numbers. Complex padstacks use KiCad Footprint Editor.
- Checked the symbol dialog, KiCad dialog, and native split pane on Windows at 150% scaling. All three fit the 1280 × 672 logical work area. Tests verified the arrow pointer, drag and undo, library save and reopen, a live Uno run after moving a schematic pin, and KiCad copy and PCB mapping with real files.
- The native Windows regression run passed 157 tests across 32 modules. The final focused run passed 19 tests across the symbol drawing, pin position, native footprint canvas, KiCad pad editor, and Model Development footprint workflow. Python compilation and `git diff --check` passed.

## 2026-12-04 - Launched the updated Desktop app

- Ran the source launcher after the editor updates. Windows showed a responsive SimuLab Desktop window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-05 - Added KiCad symbol and footprint libraries to Model Development

- **Import KiCad** browses the installed symbol libraries and opens user `.kicad_sym` files. The chooser searches the selected library, previews detached artwork, and offers available symbol units and body styles. **Use Symbol** opens a draft. **Save to Library** adds the editable part to the Components palette under **KiCad**.
- The Qt-free importer preserves original pad numbers, terminal coordinates and lead lengths, and connected pin stacks. Imported parts can be wired and included in PCB Design. They have no execution model. Off-board symbols stay out of the physical part list. A multi-unit import loads one selected unit as an independent component, and the chooser reports artwork approximations and unsupported geometry.
- **KiCad Library** browses installed footprint groups and imports custom `.pretty` folders or `.kicad_mod` files into the existing managed PCB library. A saved symbol can preview its declared footprint and suggest exact pin-to-pad matches. A pin stack needs every corresponding pad for the automatic suggestion. If a stock and imported footprint share an identifier and differ, choose the intended package explicitly. **Update Mapping** confirms the package for PCB Design.
- Verified a real installed 2N3904 import from the symbol browser through save, automatic preview of the TO-92 footprint, pin mapping, and generation of a KiCad PCB. Verified that unwired connected stacks stay tied on the board. Both browsers fit at 150% Windows scaling. The installation exposed 223 symbol library files and 155 footprint groups.
- Fixed a native cursor crash during asynchronous symbol preview reload. Detached previews now inherit the arrow cursor. Verified 30 dialog open and close cycles and 180 reloads with the pointer over a pin. The final combined Windows run passed 107 tests across 21 modules, including the existing Uno component workflow and KiCad PCB integration.

## 2026-12-05 - Imported the user KiCad library and expanded the editing and controller workflows

- **Import KiCad Folder** adds a folder's symbols to the local **KiCad** category and its footprints to the managed PCB catalog. Current installed KiCad libraries stay searchable on demand. Distinct source libraries with the same filename can coexist. A repeat import retains local edits and existing component IDs.
- Imported all 12 symbols and 23 native footprints from `D:\PROJECTS\Documents_Repo\Kicad-Library` into the normal desktop profile. Reopened all designs and verified the source hashes and footprint copy bytes. Five symbols have reviewable package suggestions. None of the source symbols declared a package. The multiplexer footprint uses a different pad-number set and needs a corrected map before PCB use.
- Six imported symbols use matching SimuLab models for the multiplexer, RS-485, 3-pin connector, MAX98357A, microSD, and DS3231. The RTC retains both physical headers and resolves their repeated terminals to the same modeled pins. Compiled AVR firmware exercised microSD SPI and reached the modeled RTC over I²C. **Assign Model** can save a separate modeled copy with a validated pin map. B0505S-1W, BTS7960B, BUZER_MODULE_, LM2596_DC-DC, WS2812, and the imported YD-ESP32-S3-N16R8 drawing still lack a verified matching model or terminal definition. The existing built-in YD ESP32-S3 and WS2812 models remain available.
- **KiCad Edit** stages a project-local copy and imports the saved symbol or footprint back into the current editor. Symbol import preserves the model, electrical terminal IDs and pad numbers. Footprint import verifies native KiCad geometry and keeps surviving mappings pending review. PCB Design refreshes its native board preview when the saved board changes on disk.
- In **Edit Drawing**, select an existing rectangle by its outline or interior. **Symbol body** edits the generated enclosure and preserves the other artwork and its terminal positions. Each rectangle has four corner handles. Verified Apply, Cancel, undo and save and reopen at 150% Windows scaling.
- Right-click each controller to assign Intel HEX for a supported AVR or merged BIN for ESP32-S3. **Start controllers** starts each genuine runtime and checks every image before execution. Group pause, resume, stop, and reset act on those runtimes. Shared electrically connected controllers are rejected, including connections through named ports. The compiler and oscilloscope still use one controller. Verified two Unos with different HEX images and an Uno plus ESP32-S3 with independent GPIO and serial projections.
- Verified the imported MAX98357A symbol and its real KiCad footprint together at 150% Windows scaling. Both KiCad Edit controls and the folder import command fit in the work area. In the installed KiCad editors, saved a revised symbol outline and moved a footprint pad from X 2.54 mm to X 3.00 mm. SimuLab picked up both changes while preserving the original KiCad library files.
- Verified installed library discovery with 223 symbol files and 155 footprint groups. The integrated Windows run passed 112 tests. The final 17 focused tests passed, including a real KiCad board preview refresh after an external atomic save. Windows emitted a handled COM diagnostic during Qt automation and both runs exited successfully. Python compilation and `git diff --check` passed.
- Launched the updated source in the normal desktop profile and verified the responsive YD ESP32-S3 GPIO4 lab window. The imported KiCad assets are stored in this profile.


## 2026-12-05 — Desktop startup

- Launched the current source with `Run-Desktop.ps1`. Verified a responsive Windows main window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-05 - Physical grids and toolbars in the component and footprint editors

- Added mm and mil selectors and the four physical grid presets from the supplied reference. The equivalent pairs are 2.54 mm and 100 mil, 1.27 mm and 50 mil, 0.508 mm and 20 mil, and 0.254 mm and 10 mil. Switching units retains the selected physical spacing and saved dimensions.
- The Component Editor shares its grid preference with Edit Drawing. Presets drive the symbol grid, pointer snapping, and keyboard nudges. The drawing inspector displays vertex coordinates and stroke width in the chosen unit. Auto retains the existing proportional symbol grid.
- Native footprint editing and Edit KiCad Pads use the selected grid for pad dragging when Snap is enabled. Their former 0.5 mm and 0.1 mm settings remain defaults. Inspector coordinates, pad dimensions, drill sizes, and spacing display in the selected unit. Native footprint outline dimensions follow the same preference, and footprint geometry remains millimetre-based.
- Reused the grid and length widgets from `ui/editor_grid.py` and palette-aware toolbar icons from `ui/editor_icons.py`. Verified Model Development, Edit Drawing, and Edit KiCad Pads on Windows at 150% scaling. The windows and unit menus fit the work area, and switching units retained keyboard focus.
- The native Windows integration run passed 54 tests across the component, drawing, footprint, and KiCad workflows. The tests cover physical snap gestures, unchanged geometry on unit switches, and saving the expected millimetre coordinates. Python compilation and whitespace checks passed.
- The full offscreen run, started before the last layout and test adjustments, reported 348 passed, 5 failed, and 12 subtests passed. Its five failing checks passed in targeted Windows reruns, covering compact editor sizes, physical symbol nudges, component shortcuts, and the wire theme. The final compact footprint and physical symbol nudge tests also passed offscreen.

## 2026-12-06 - Desktop startup

- Launched the current source after the editor grid and toolbar updates. Verified a responsive Windows main window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-06 - Direct symbol and footprint edits and virtual lab instruments

- In **Edit Drawing**, corner and edge midpoint handles reshape boxes, ellipses, text bounds, and paths where applicable. The hover cursor shows the available edit. Drag from empty canvas to select artwork and move the group as one undoable operation. Pins have separate editable lead lengths that keep their electrical endpoints fixed. The grid fills the visible editable canvas, and the ordinary mouse wheel zooms toward the pointer.
- Native footprint and **Edit KiCad Pads** canvases share marquee and resize gestures. Pad handles respect rotation, shape, and drill limits. The native body outline resizes around the origin. Imported KiCad outlines and complex padstacks can be edited in **KiCad Edit**. Both canvases show the selected grid across the viewport and use ordinary wheel zoom.
- **Save to Library** retains the opened local design identity. **Save As** copies the draft under a new name and valid unique ID. Stock entries remain editable as local variants. New artwork remains layered over the original symbol. The labeled **KiCad Edit** command stages a working copy and imports verified changes. The working copy flow preserved the actual MAX 98357A source artwork, electrical pins, and original library bytes.
- **Tools → Oscilloscope** places a simulation-only two-input component. Wire CH1/CH2 and press Run to open acquisition. The scope provides voltage and 2 V threshold logic views, frequency and rising-edge readouts, hold, and CSV export of the displayed trace. **1 kHz Oscilloscope Lab** uses the native circuit solver to exercise a 0–5 V generator and a 0–2.5 V equal-resistor divider without MCU firmware. The same wired input path also acquired a real AVR firmware waveform.
- **Signal Generator** provides ideal square, sine, triangle, and sawtooth sources. **Pattern Generator** clocks up to 256 hexadecimal bytes across D0–D7. Tools also exposes the existing DC voltmeter, DC ammeter and serial terminal, plus a DC wattmeter with separate voltage-sense terminals and a 0.1 Ω series shunt. PCB planning omits the bench instruments and flags wires removed with them.
- Labcenter's instrument catalog guided the native implementation. The current scope is two-channel and ground-referenced. The AVR bus monitor observes modeled protocol calls. CAN/CAN FD, programmable protocol injection, higher-channel triggering, AC power analysis, and full SPICE sweeps remain separate engine work. [Labcenter virtual instruments](https://www.labcenter.com/instruments/)
- Verified the integrated Windows suite with 378 tests and 12 subtests passing. The subsequent Windows integration run passed 38 focused tests, and the final instrument regressions passed 16 further checks after the last layout and sampling changes. Python compilation, Node syntax checks, and `git diff --check` passed. The I²C and SPI tests used actual AVR firmware bus traffic and verified that controller replacement discards stale frames.
- At Windows 150% scaling, verified readable generator and scope pin labels, separate routed lab signals, and a scope window inside the work area. Verified scope 1000 Hz on both divided-voltage channels, live switches plus run/pause/resume/stop/reset, and project save/reload. A real ESP32-S3 runtime measured a 100 µs median period across 123 periods of a 10 kHz generator with rate-aware slices.
- Launched the updated source in the normal profile and verified a responsive Windows window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-06 - Relaunched SimuLab Desktop

- Started the current source on request and verified the responsive Windows main window with the YD ESP32-S3 GPIO4 lab open.

## 2026-12-06 - Symbol drawing gestures and editable LED artwork

- Right-drag pans the Edit Symbol Drawing canvas. Middle-drag still pans, and a stationary right-click still finishes an open path. Drag a selection box from empty space to reselect artwork after deselecting it. A box can also reselect a bare symbol body.
- Drag a wire endpoint in Select mode to reposition a pin. The inner handle still changes lead length. The move preserves the electrical terminal ID and lead direction and is undoable. Local libraries and KiCad export use the saved drawn position. The detached canvas omits the generic Component preview label.
- The standard LED lens appears as an editable ellipse in the Objects list and can be selected by clicking inside it. A customized ellipse retains its live LED highlight. Removing the lens and saving keeps it removed in that local design.
- Verified 67 focused Windows tests, including right-drag, marquee reselection, pin move and undo, KiCad export, and LED hit-testing, live color, and library reopen. Python compilation and whitespace checks passed. Launched the current source and verified the responsive YD ESP32-S3 GPIO4 lab window.

## 2026-12-06 - Designators, boardless Run, and editor preferences

- Added a Designator prefix to the Component Editor and a reference field to the Hardware Inspector. New parts and pasted or duplicated copies receive a free reference on the active circuit. LEDs default to L? and controllers to U?. View → Reannotate renumbers all sheets in sheet, Y, X, and stable ID order as one undoable edit. KiCad sync uses assigned references and retains its legacy reference behavior for unannotated parts.
- Run circuit starts the genuine boardless solver for nonempty projects without a controller. Tested a DC supply, resistor, LED, and momentary switch with no lab instrument or firmware. A blank workspace displays a placement hint. Imported parts require a compatible electrical model for simulation.
- Drag the legend and value independently on Hardware. The offsets survive save and undo. Right-click provides clockwise and counterclockwise quarter turns and horizontal/vertical flips. Captions stay upright, pin identities stay stable, and layout-only edits preserve a running circuit session.
- Edit → Unit sets the shared mm/mil display default in Hardware, symbol and footprint authoring, and the PCB workspace. Native schematic dimensions retain their canonical scale, and PCB and footprint geometry remain millimetre-based. View → Cursor offers a small crosshair and a viewport-wide crosshair, with the standard pointer available. Both defaults persist in desktop settings.
- Component and native footprint selectors now use categorized, searchable pickers. The managed footprint pane follows the selected component to retain its assignment safeguards. The KiCad footprint chooser searches within library groups. Preview grids reach the viewport edges, and Edit Symbol Drawing omits the always-visible dashed frame.
- Verified 405 Windows tests and 12 subtests, followed by 28 focused tests after the final Library Search button and grouped model picker. The native 150% smoke verified upright captions, the component context menu, the authoring grid/crosshair and group search, and preference persistence. A real KiCad board sync applied swapped managed references. Python compilation, Node syntax, and whitespace checks passed.
- Launched the updated source and verified its responsive Windows main window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-07 - SimuLab Desktop window check

- Brought the existing responsive SimuLab Desktop window forward with the YD ESP32-S3 GPIO4 lab open.

## 2026-12-07 - Dedicated red/green bi-colour LEDs

- Added three stock parts under Components → LEDs. The two-pin antiparallel part lights green with pin 1 positive and red with pin 2 positive. The three-pin parts have independently controlled red and green dies with either a shared cathode K or a shared anode A.
- The symbols use the supplied red and green diode artwork as a reference. Their shapes, emission arrows, and terminal leads are editable in Model Development. Local variants retain their exact model terminals, per-colour forward voltage, and L? designator. Search accepts common bi-colour spellings.
- The desktop catalogue describes each die by channel, anode, and cathode. The shared runtime solves the current through each die and the Hardware canvas brightens only the corresponding artwork. The same solver serves boardless circuits and firmware-driven signals. Cases with antiparallel LEDs in series use a resistive trial to determine the starting direction before solving the actual diode drops.
- PCB Design accepts an explicit footprint and pad map for each type. The physical package and pad order are selected for the actual part.
- Verified 66 focused Windows tests and two subtests covering electrical polarity and both directions, shared-terminal branches, series operation, real Uno firmware, native canvas drops, and edited component saves and PCB mappings. Inspected the three native symbols at 150% Windows scaling.
- The broader suite returned 417 passes and 12 passing subtests. It had loaded the earlier footprint inventory assertion and recorded a dock-edge hover timeout. The final footprint checks and dock-edge tests passed together in a fresh 16-test run. Python compilation, Node syntax, JSON, and whitespace checks passed.
- Opened the updated app on a responsive untitled canvas using a separate local profile while the existing GPIO lab remained open.

## 2026-12-07 - Powered LED circuit and compact component controls

- The default 5V, 12V, and GND symbols now provide nominal voltages on undriven Desktop simulation nets. Direct drivers take precedence, and shorted rail defaults report a solver conflict. Custom rail names and VCC remain named connections. Browser and PCB projections retain the named connections without the Desktop voltage defaults.
- The controller-free toolbar reads Run. Both the live DC preview and Run use the same rail defaults. Verified the user's recovered 5 V circuit on an isolated copy. The common-anode LED red branch drew 13.913 mA through its shared 220 Ω series resistor while green drew 0 mA.
- Component tree groups and grouped model and footprint selectors start folded. Search opens matching groups and restores the user's folds when cleared. Right-aligned the six Component Editor identity labels 6 logical pixels from their fields.
- Replaced the oversized stock standard and colour LED cards with compact schematic diode symbols. Their Library stock variants use the same editable geometry and still light when saved and placed. Reduced stock RGB, bi-colour, and WS2812B graphics while keeping their electrical pin IDs. Verified all ordinary LED variants, RGB channels, and both bi-colour polarities in the solver. Real Uno firmware drove a WS2812B frame with zero decoder errors.
- The combined Windows run passed 214 tests and two subtests. Four focused library-fold and identity-label regressions passed separately. Inspected the Hardware symbols, startup folds, and label alignment at 150% Windows scaling.
- Opened the updated app in the responsive LED circuit review window using a separate copy of the recovered circuit.

## 2026-12-07 - Compact resistors, light indicators, and proximity sensors

- Stock resistors use short wireable pins and a small schematic zigzag, with one resistance caption. The IEC rectangle remains available, and the built-in resistor's stock editor uses the same vector artwork. Existing wires still attach by pin ID.
- LEDs use neutral grey while inactive and show the emitted colour when driven. RGB and bi-colour dies follow their independent currents, WS2812B pixels follow their decoded data, and the IR source follows its simulated emission state. Optoelectronics now groups the LEDs, IR devices, LDR, and displays in the palette and placement menu.
- Added a two-pin LDR with an entered illuminance of 0 to 100,000 lux. The shared DC solver sees 1 MΩ in darkness and 10 kΩ at the default 100 lux, approaching a 100 Ω high-light limit. Properties shows its solved resistance, voltage, and current. Live value changes and undo retain the running session.
- Added a two-pin normally open magnetic proximity switch. Double-click toggles the magnet near or away and operates the live reed contact. Properties sets the initial state. Model Development opens the selected magnetic part and its footprint pane. Both physical sensor packages can be mapped to chosen footprints.
- The combined Windows run passed 206 tests and two subtests. The previous single-heading resistor search expectation was updated because the new photoresistor also matches. All 32 targeted tests passed afterward. Verified grey/colour pixels, wire placement, live switches, boardless LDR and actual Uno input response. Inspected all six resistor symbols and the menu at 150% scaling. Python, Node, JSON, and whitespace checks passed.
- Opened the verified Optoelectronics and sensors demo in a separate responsive desktop window. Its reed contact controls the red LED, and its LDR divider resolves the independently entered light level.

## 2026-12-07 - PCB connections, YD ESP32-S3 footprint, and workspace controls

- Verified that simulation conversion assigns real pad nets in the saved KiCad board. The interactive preview now shows unrouted connection guides from KiCad electrical connectivity, counts them in the footer, and uses partial track endpoints as routing progresses. View → Show Unrouted Connections toggles the overlay. Print, PDF, and fabrication output still use the board and selected plot layers.
- The YD-ESP32-S3 V1.4 catalog footprint now uses the manufacturer's 44 plated pads, 2.54 mm pin pitch, 25.40 mm row separation, and 27.94 × 57.15 mm PCB outline. Preserved the existing simulator pin mapping. The manufacturer's drawing shows a 6.24 mm antenna overhang. Verified the dimensions and drills independently against the official metric drawing and Altium PCB opened in KiCad 10.
- Existing bindings are retained. In Footprint Assignments, select the YD part and choose Use Catalog Footprint, then update from simulation. Verified genuine KiCad replacement on an unrouted legacy copy and safe refusal with byte-identical output on a routed copy.
- The PCB preview zooms toward the pointer on the mouse wheel and pans in both axes with a left drag. Top menus now group commands under File, Board, Footprints, View, and Fabrication. File → Page Setup holds paper, orientation, and scale.
- Verified native panning and zoom at standard and 150% scaling. Real KiCad tests cover named-net transfer, partial and completed routing, mirrored overlays, existing-board preservation, and PCB PDF export. In the combined run, 18 tests passed before correcting one legacy footprint-name expectation. The YD workspace update and menu configuration tests both passed on a fresh rerun.
- Opened a new YD ESP32-S3 PCB review window. Its saved KiCad board displayed 10 unrouted connections, the widened footprint, and the five top menus.

## 2026-12-07 - One-click PCB creation and offline routing

- PCB placement uses physical package geometry. KiCad had included oversized library placeholder text and parked even a small resistor outside a compact board. Updates reclaim previously parked unrouted footprints when they fit. The workspace fits placed parts and copper after an update and still offers a separate Fit Board command.
- Tools → Create PCB from Simulation and the PCB workspace's Create PCB button place, route, and check the active schematic using local KiCad 10. The first board saves to the desktop profile's `pcb` folder. For implicit 5V or 12V and GND, a verified 5.08 mm two-position terminal can expose the external supply. The note records positive and return pads. An explicit supply or connector takes precedence, and a possible signal driver suppresses the generated input.
- The native PCB workspace has a command bar, separate Footprints, Board, and Layers panels, fit controls, and a footprint inspector. Select a footprint to highlight it, double-click to focus, or use Move Selected to set the location and rotation of an unrouted part. KiCad remains available for manual trace editing and advanced rules. PDF and print use their own layer selections.
- AI Route performs offline geometric search with trace length and via costs. It adds real front/back copper and through-vias. KiCad checks the staged board before publishing. The generated tracks are grouped by net so later updates can clear affected automatic copper while keeping manually routed copper protected. One-click updates stage synchronization and routing together. Search is bounded and does not solve impedance or differential-pair constraints.
- Audited all 120 stock component kinds. All 104 placeable kinds have profiles, and 16 simulator instruments or logical symbols are omitted from placement. Verified 105 placements with KiCad including the alternate WS2812 strip connector. Added datasheet-backed footprints and pad maps for the GL5528 LDR, Littelfuse 59165 reed switch, Kingbright RGB LED, and three Kingbright bi-colour LEDs. Connector profiles describe the on-board connection to off-board hardware.
- Recreated the 5V → LED → resistor → GND example in the native window. The saved PCB showed three footprints and nine track segments, with zero unrouted connections and zero KiCad DRC errors. The crossing-net fixture used six segments and two vias and passed KiCad checks. Offline routing tests verified rollback for a keepout and a concurrent rule-file change. The native UI selection passed 10 tests, and the footprint/assignment selection passed 40 tests.
- Nine focused simulator checks passed. They covered nominal rail behavior, the boardless run workflow, and a real Uno firmware run driving an RGB channel. The PCB workflow uses the bundled routing worker and the installed KiCad 10 toolchain.
- The final 19-test board selection passed package placement and off-board recovery, coordinate moves, KiCad export, manual copper preservation, and transactional regeneration. Regeneration replaced owned copper on a changed net, kept a no-op rerun byte-identical, and preserved the previous board when a staged route failed.

## 2026-12-07 - Editable PCB canvas and top menus

- Removed the PCB command toolbar. Board now groups creation, simulation update, outline resizing, and the full KiCad editor. Route groups manual and automatic routing. View holds the fit controls and Show Inspector. Fabrication holds Check Board and fabrication export. The window sizes itself to the available screen area.
- After updating from simulation, click or drag a footprint directly on the board. R and Shift+R rotate in opposite directions, F changes its board side, and the context menu opens precise placement, reference, value, and lock controls. Editable footprint data comes from the real KiCad file. Repeat simulation updates keep user-edited PCB references and values while the schematic reference is unchanged.
- Manual routing connects pads on the same net, accepts intermediate corners, and writes copper with the chosen width and layer. Select straight copper on the canvas or in Tracks to edit its width and layer or remove the segment. Resize Board Outline supports rectangular outlines. Board → Open Full Board Editor (KiCad) opens the same PCB for zones, arbitrary outlines, and advanced routing and rules.
- Board edits are staged and checked with KiCad. Moving or flipping a footprint guards attached manual copper, and affected unlocked automatic traces can be cleared for rerouting. The session undo and redo history restores exact board bytes and checks for external board and rule changes before writing.
- The real native workflow passed simulation update, viewport drag, 90° rotation, retained footprint UUID and net connectivity, and byte-identical undo. Footprint tests covered position, orientation, side, lock, value, reference, linked updates, stale changes, and manual copper protection. Nine focused simulator checks passed, including real Uno firmware and boardless operation.
- Fourteen focused workspace and canvas tests passed. Two real-board tests verified manual routing, track editing and removal, automatic-group detachment after a manual edit, rectangular outline resizing, and byte-identical rollback for rejected copper and stale changes. Inspected a native screenshot of the larger workspace after moving R1.
- On Windows, a KiCad subprocess could finish while an inherited output pipe kept the PCB job waiting. KiCad command capture now uses temporary files with the same UTF-8 and newline behavior. The inherited-output regression passed and the native one-click powered LED workflow passed again.

## 2026-12-07 - Edit the saved generated PCB directly

- The open Windows instance predated the PCB canvas editor. Added `Run-Desktop.ps1 -PcbProject` and the desktop `--pcb` option to open a board or PCB manifest directly. Opened the user's saved generated PCB in the current SimuLab editor from an isolated recovery profile. Verified the live layout, selected R2 on the canvas, and checked its native context menu.
- Reproduced a rejected rotation on a copy of the generated board. R2's original anchor was close to the top edge. In-place rotation or flipping now moves an overhanging footprint inside a rectangular outline before the existing overlap and design-rule checks. Exact X/Y edits still enforce the requested coordinates. The native manual-copper warning points to Tracks and Route Between Pads.
- Verified the copied board's R2 rotation at 90° and an inward adjustment from Y 43.5 mm to Y 49.195 mm. Five affected automatic segments were cleared and two unrouted connections remained for SimuLab's AI Route. The original file digest was unchanged by the test. The real edge-rotation and generated-copper regressions passed. The focused Qt suite exited successfully with 11 passes and emitted the known Windows COM diagnostic during event processing.

## 2026-12-07 - Desktop startup

- Launched the current checkout with `Run-Desktop.ps1`. Windows confirmed a responsive SimuLab Desktop window with the restored YD ESP32-S3 GPIO4 lab.

## 2026-12-07 - PCB overwrite, responsive editing, and manual routing

- Update PCB from Simulation asks before using an existing SimuLab PCB project. Yes uses the saved layout and settings alongside explicit draft changes. No leaves both files untouched. The update checks the selected manifest revision before publishing. Verified with real KiCad that an added LED appeared while the saved resistor's UUID, position, angle, and custom pin mapping remained intact.
- The operation indicator is a 2 logical pixel line along the bottom. Moves, rotations, and manual traces show pending feedback while KiCad validates staged edits. Subsequent placement gestures or routes can queue. Rejected edits clear dependent work and restore the confirmed board on the canvas. Pad, placement, and connection inspection now shares one KiCad board load. When the board and companion rule file digests match, the next edit reuses the prior accepted DRC result as its baseline.
- On an isolated copy of the most recent PCB, the move overlay painted in 7.9 ms in the measured offscreen Qt run. Full KiCad checks still run before publication. Verified transient Windows sharing-lock retries with revision checks before another write attempt.
- The route controls provide copper layer, track width, 45° and free-angle bends, and through-vias. X toggles the route tool, V arms a via, Backspace takes back the last corner or via, and Esc cancels the sketch. Tracks can be edited or unrouted by segment or net. The real Qt and KiCad workflow wrote front and back copper with a via, returned an airwire after unrouting, and restored the exact board with Undo. Pad-to-pad routing and through-vias are supported in SimuLab. The full KiCad editor handles advanced routing.
- The final Windows regression run passed all 18 selected tests, including existing-project overwrite and native multilayer routing, net unroute, and undo. The updated desktop window was launched on an isolated review copy.

## 2026-12-07 - In-process PCB editing and saving

- Replaced the PCB workspace's external inspection, plotting and edit jobs with a Qt-free local PCB document, geometry checks, SVG renderer, and revision-guarded atomic writes. The editor preserves untouched S-expressions and edits the same `.kicad_pcb` file. Footprint placement, rotation and flip, rectangular outline edits, track properties, manual routing and unrouting, view changes, undo and redo, and print/PDF use the local path.
- Simulation updates and new PCB creation also use the local engine. Linked placements and unrelated copper are retained on updates. The router uses the board outline, enabled copper, routing defaults, and keepouts to search locally. Existing embedded packages can be reused. New stock placements can use local footprint library files, while nine geometry profiles ship with the desktop app.
- Check Board Locally covers connectivity, outline, clearance, track width, and via dimensions. Custom rule programs, zone refills, and advanced fabrication verification need the optional full board editor. Gerber and drill export and opening the external editor remain explicit KiCad commands.
- With subprocess launches blocked, moving R2 on a copy of the user's PCB saved in 59.2 ms. The saved board, SVG, and airwires were ready in 76.2 ms. Automatic routing and saving took 204.4 ms and resolved all three open connections with 12 segments. The original board's bytes matched before and after. An isolated Native PCB Review window was launched in the updated app.
- The final Windows regression run passed 57 selected tests. It covers native and legacy board documents, overwrite prompts, edits and undo, routing and local checks, canvas rendering, and the simulation-to-PCB and PDF workflows with KiCad execution blocked. All 32 PCB Python modules parsed and `git diff --check` passed.

## 2026-12-07 - Native PCB workspace launch

- Started the updated desktop app with the latest saved PCB project. Verified a responsive SimuLab Desktop window and a populated PCB Workspace with native routing controls.

## 2026-12-07 - Routed footprint movement and routing sidebar

- Reproduced the snap-back on the latest routed PCB. The footprint and its traces were unlocked. A blanket guard against moving a pad attached to manual copper rejected the drop. The native editor now replans affected leads, retaining fixed branches, unaffected copper, and the original terminal segment identities where a segment is rebuilt. Explicit locks and physical clearance still apply. If a lead cannot be reconnected within the local search budget, a clear drop can retain the existing copper and show the new unrouted guides. The move and copper changes share one undo entry.
- Hold the left mouse button on a footprint and tap Space once per 90° clockwise turn. The preview rotates around the footprint anchor. Releasing saves the final move and rotation together. Escape cancels the gesture.
- Moved Route Between Pads, Layer, Width, Bend, and Via to a reusable left sidebar. Drag the divider to resize, or click the centered tab to collapse and restore the pane. The right inspector stays available and the canvas takes the released width.
- With subprocesses blocked, moved R2 on a copy of the user's routed PCB 10 mm right and rotated it 90° clockwise. Native save took 104.0 ms, reconnected two leads, retained the other four tracks byte-for-byte, and left zero unrouted connections. The original PCB checksum matched. Verified the expanded and collapsed sidebar renders and passed 66 focused Windows tests, including routed drag, a fixed branch, locked copper, Space rotation, undo, and the sidebar divider.
- Opened the updated PCB Placement Review workspace on a separate copy and verified the native window, left routing sidebar, midpoint hide button, and loaded copper preview.

## 2026-12-07 - Updated PCB workspace launch

- Started SimuLab Desktop on the latest saved PCB. Confirmed the app was responding, the PCB Workspace displayed the board with zero unrouted connections, and the left routing sidebar was available.

## 2026-12-07 - PCB panning, clean rerouting, drawing, and copper pours

- Right-button dragging pans the canvas. The hand cursor appears when the drag starts and returns to the pointer on release or cancellation. A stationary right click still opens the appropriate context menu or cancels the active route. Left dragging moves a footprint or unlocked straight track.
- Reproduced redundant copper buildup on the user's routed PCB. Four successive R2 moves grew the old copy from 48 to 60 segments. The updated native editor replaces the affected nets' unlocked copper with a fresh route, preserves unrelated nets and locked copper, and retains the existing copper with guides if a clean route cannot be applied. The same four moves rebuilt the copy to 13 segments and stayed at 13, with zero unrouted connections. The original board's bytes matched.
- Dragging a straight track moves its saved geometry while preserving its UUID, width, layer, net, and copper connections. Repeat drags replace the generated joins. Clearance or connectivity failures preserve the saved board. Undo restores the previous file bytes.
- The left sidebar has line, polyline, rectangle, circle, arc, polygon, text, embedded reference image, dimension mark, copper pour, and local board-check tools. Artwork writes to the chosen board layer and supports undo. Polygon pours choose copper layer, net, and clearance, store filled copper in the board, and reflow after native canvas edits. Explicit refill is available in Fabrication. The local pour uses Shapely for clearance, cutouts, and holes. Imported foreign zones remain protected.
- Verified the updated sidebar visually and opened PCB Tools Review on a copy of the rerouted board. The focused Windows suite passed 96 tests, including right-drag cursor behavior, track drag and undo, saved artwork, polygon pour and refill, and repeated footprint moves. Checked Python and PowerShell syntax and `git diff --check`.

## 2026-12-08 - PCB tools launch

- Started the current desktop app with the latest saved PCB. Verified the responsive workspace, the left drawing and copper pour tools, and zero unrouted connections.

## 2026-12-08 - Live PCB editing, sheets, and board inspection

- Track and footprint drags render a connected draft using the native routing engine as the pointer moves. The worker coalesces pointer updates and checks the displayed board revision. A failed search retains the last connected draft, and release retains it until the saved view is ready. Escape cancels and restores the saved view. Board files stay untouched during the gesture. On two existing boards, valid small footprint frames took 12.6–42.3 ms and track frames took 11.6–21.4 ms in a read-only native render check.
- The sidebar has Select Objects and Draw Track modes, layer/width/bend controls, a Sheets list, and artwork tools. Camera panning uses right drag. A stationary right click clears selection or exits routing. Left-drag a marquee, drag or rotate its objects as a group, or copy, paste and delete them. Board text and footprint labels can move by mouse. Handles resize supported artwork including lines, rectangles, circles, arcs, polygons, images and text. Group edits share an undo operation and preserve route connections or reject the edit when the existing connection cannot be retained.
- Drawing uses a crosshair until completion, Shift for constrained shapes or lines, and Ctrl for centre-origin rectangles and circles. The bottom Command field accepts millimetre coordinates and selected-object operations. Enter `help` there for syntax. Double Escape keeps the workspace open. Exit is last in File. View saves the selected Dark, Light or High Contrast PCB theme to the local profile.
- Create PCB from Scratch produces a native board with a closed rectangular outline and matching project settings. Footprints → Place Footprint accepts local KiCad or SimuLab footprint files and sets named nets by pad for native routing. New sheets are separate native PCB files listed in a guarded sidecar. Double-click to switch sheets. Editable title, date, revision, organization, drawn-by and notes fields round-trip into native title blocks and print/PDF frames.
- View → 3D View orbits, pans and zooms the closed-outline board and shows thickness, cutouts, drill openings, copper and silkscreen. The viewer currently uses board geometry and omits component body models. Local editing, these previews, sheet creation and 3D use no KiCad process. The optional editor and fabrication commands remain available through their menus.
- Opened a native Windows PCB Workspace Review on a separate copy of the saved board and confirmed both a visible window and a loaded plot with zero unrouted connections. Inspected the light-theme and 3D captures in `artifacts/pcb-light-workspace.png` and `artifacts/pcb-3d-board.png`. The original board checksum matched.
- The focused native PCB suite passed 100 tests on Windows, including snapshot revisions, drag-to-release handoff, track/footprint and group connectivity, text and resize handles, commands, sheets, 3D and title-block printing. The end-to-end move, anchored rotation and undo test explicitly disables KiCad invocation. Updated earlier PCB roundtrip and footprint tests to use the Board menu actions, widened the schematic theme test enough to click Wiring, and aligned the library search assertion with the bundled photoresistor.
- Broader verification exposed a compatibility case for injected board providers that omit a footprint layer or supply a copper layer as a single field. Selection now uses the footprint side or front default and accepts both copper layer representations. The stock-connector workflow and the focused geometry and workspace checks passed together (12 tests).
- One separate headless test run encountered a Qt access violation. The same move test passed with KiCad disabled in isolation, the forced-garbage-collection PCB batch passed 38 tests, and the crash did not recur in 100 teardown stress iterations with completed or outstanding preview work. The isolated move test released the pointer before a preview worker started.

## 2026-12-08 - PCB tooltip and menu contrast

- The theme now pairs the tooltip panel color with readable tooltip text and sets the foreground for highlighted menu bar and dropdown items. Disabled menu items stay muted. The PCB canvas hint wraps across three lines.
- Reproduced the poor contrast in rendered Qt popups and verified the correction in Dark, Light, and High Contrast. The focused Windows run passed 34 tests. Inspected native captures of the active Board menu, highlighted dropdown row, and canvas tooltip in `artifacts/pcb-contrast-menubar.png`, `artifacts/pcb-contrast-board-menu.png`, and `artifacts/pcb-contrast-canvas-tooltip.png`.

## 2026-12-08 - Simulation wire editing, annotations, and sheet properties

- Left-drag a schematic wire segment to reshape it with a live preview. Release on empty canvas to save one undoable edit, release on another wire or pin to branch, or press Escape to cancel. The route keeps its electrical endpoints. Manual bends translate when both terminals move together, including grouped junctions. Custom bends are saved in native workspace JSON and removed from portable electrical projections.
- Values, ratings, and pin labels are hidden on placed components by default. Ordinary references and named signal connector labels remain visible. Power symbols, including GND, start without text. Component Properties has visibility controls, and simultaneous identical power captions render once. Hidden captions are excluded from Fit Canvas. Canvas clicks open Properties, and Components list clicks still open the floating preview.
- Click empty canvas to edit the current sheet in Properties. The form offers A5, A4, A3, A2 and Custom, with portrait or landscape and custom width and height. Existing custom dimensions load as saved. The bottom-right title block shows the project, drawing title and number, author, organization, date, revision, and sheet count. It can be hidden per sheet. Workspace retains the Sheet settings dialog, and the canvas footer now contains sheet tabs and the add-sheet button. [ISO paper dimensions](https://www.cl.cam.ac.uk/~mgk25/iso-paper.html), [schematic page setup reference](https://docs.kicad.org/10.0/en/eeschema/eeschema.html).
- Workspace → Add Sheet Connector places Input, Output, or Bidirectional connectors. Wire each connector to a local endpoint and enter the same case-sensitive Net name on each sheet. Hover lists matching sheets, and the context menu can open a matching sheet and select its connectors.
- The focused Windows suite passed 91 tests and 10 subtests, including group dragging, mouse-drag routing, cancellation and undo, annotation persistence and alias rendering, wheel zoom after fitting A2 portrait, and real Uno firmware driving an LED across saved sheets. Inspected the native A4 rendering and opened a responsive copy of the YD ESP32-S3 GPIO4 lab with the new inspector and title block. The source recovery file checksum matched before and after launch.
- The broader suite was stopped during the KiCad-backed PCB tests. Its earlier Properties dock assertion was updated for the shared sheet and component inspector, and the revised check passed in the focused suite. Python compilation and `git diff --check` passed.

## 2026-12-09 - Enter to confirm values, sheet tabs, and Quick Parts

- Sheet Properties commits typed names, dimensions, and title-block fields on Return or keypad Enter. Paper, orientation, and title-block visibility apply on selection. The shared value-entry binding also commits component Properties and accepts symbol drawing and pad geometry in place. Draft editors retain their explicit save actions. Ordinary modal forms use their confirmation action, and multiline editors accept a newline.
- Sheet tabs have a context menu for Rename, Delete, Move Left, and Move Right. Reordering preserves implicit and explicit component membership and the running firmware session. Populated deletion asks for confirmation, removes the selected sheet's local parts and wires in one undoable operation, and protects the final sheet.
- View and Wiring open the compact Quick Parts tool window. Select 3.3V, 5V, 12V, GND, Input, Output, Bidirectional, either resistor symbol, or the 104 ceramic capacitor, then click the active sheet to place it. Escape cancels placement from either the canvas or the focused palette. The window remembers its position and visibility. The named 3.3 V rail uses the simulator's existing explicit-driver precedence and can project into a physical power-entry connector.
- Capacitors groups six nonpolar and electrolytic symbol styles with the 104 ceramic preset. The markings follow the supplied drawings, with the top terminal positive on polarized variants at their default orientation. Capacitance and nominal voltage are editable. The 104 marking denotes 100 nF. The reusable model calculates steady-state terminal voltage with zero DC current through the ideal capacitor. Charging, discharging, and AC behavior remain outside this model. [Capacitance marking reference](https://www.vishay.com/docs/23140/geninfodcdiscrfisafe.pdf).
- Stock PCB suggestions use the Vishay size 15 leaded ceramic and Panasonic ECEA1HKA100 radial electrolytic package profiles. Polarized pin 1 maps to pad 1. [Vishay K-series datasheet](https://www.vishay.com/docs/45250/kgseries.pdf), [Panasonic KA datasheet](https://industrial.panasonic.com/cdbs/www-data/pdf/RDF0000/ABA0000C1050.pdf).
- The integrated Windows run passed 159 tests and 10 subtests. Verified both Enter keys, focused-palette Escape, all ten Quick Parts placements, tab reordering during a paused AVR session, the 3.3 V meter reading and physical net projection, and an open DC capacitor branch alongside a running LED branch. A separate 46-test selection included stock footprint generation and PCB placement. Inspected the native sheet inspector, Quick Parts, and capacitor symbols. The updated Windows app opened a responsive copy of the GPIO4 lab and exited cleanly. The source recovery checksum matched before and after the check.

## 2026-12-09 - Compact signal ports and shared schematic previews

- Input, Output, and Bidirectional ports use compact continuous directional glyphs. Start or end a wire on the left stem. The junction circle and distant stub are removed, and the stem shows a hover marker. The optional named net caption stays on the connector. Saved port pin IDs and wire waypoints remain usable when the wire reconnects to the new attachment geometry.
- The floating Components preview and simulation canvas use the same schematic renderer, pin and caption visibility, theme, and catalogue geometry. Preview fitting excludes hidden labels. Both placement and the preview use the same defaults and reference allocator. A matching open popup refreshes from the actual dropped component, including its assigned reference. The PCB footprint resolves separately through the registered kind and physical pin map.
- Compared the default symbol art and terminal geometry for all 128 registered stock kinds, rendered both ESP32 views at the same scale, and tested direct wiring and editing after reopening a saved input port route. Verified 111 placeable component profiles and all 44 physical pin mappings for the YD board. The schematic identifies V1.3 and the PCB catalogue labels its independent header profile V1.4. The virtual debugger and console remain schematic terminals. The focused footprint and assignment suite passed 23 tests.
- The integrated Windows run passed 126 tests, including actual canvas drops, preview references, all three wireable ports, real Uno execution through matching ports on different sheets, and the separate symbol and footprint editors. Inspected `artifacts/compact-signal-ports.png` and `artifacts/library-preview-esp32-parity.png`.

## 2026-12-09 - Signal port menu artwork

- The Wiring menu now shows IN(I), OUT(O), and BI(B). The shared Wiring and Quick Parts icons use the reference arrowheads and short stems. The schematic preview and canvas extend the same artwork to the single left wiring anchor.
- All 33 focused Windows tests passed, including icon stroke checks, placement, schematic preview parity, and saved wiring. Inspected the native Wiring menu capture at `artifacts/wiring-icons-reference.png`.

## 2026-12-09 - Floating Schematic Tools toolbox

- Replaced the Quick Parts strip with a single movable **Schematic Tools** window under View and Wiring. Its 23 icon buttons are grouped by Power, Nets, Wiring, and Parts. Tooltips, keyboard placement cancellation, and saved window position and visibility are available. The toolbox receives its available tools and artwork from the host.
- Added protective earth, analog ground, three net flag shapes, and an attachable net label. PE and AGND each define separate passive named nets. Give flags or labels a matching net name to connect their wired terminals. Input, Output, and Bidirectional sheet connectors retain their existing placement and cross-sheet behavior.
- The Junction tool inserts a junction into a wire or places one on the sheet. No Connect toggles an X on an unwired terminal and suppresses its unconnected-pin report. Wiring that terminal clears the mark. The Short tool places a two-terminal ideal link. The live voltage probe reads relative to simulation ground, and the Test Point places a component with a PCB footprint. [Schematic symbol reference](https://prodocs.easyeda.com/en/schematic/view-floating-tool/).
- Differential Pair creates editable positive and negative labels from a shared name. Wire them to separate nets to carry the `_P` and `_N` names into PCB generation. Pair routing and tuning are PCB editing operations. [PCB pair naming](https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html#routing_differential_pairs).
- The focused Windows suite passed 117 tests and 10 subtests. It covers all toolbox placements, Escape from a focused button, restored window position and visibility, real circuit readings, and PCB pair names. Opened and inspected the native 255 × 246 toolbox with both desktop themes. Captures are in `artifacts/schematic-tools.png` and `artifacts/schematic-tools-light.png`.

## 2026-12-09 - Dark with White Canvas theme

- Added **Dark with White Canvas** to **View → Theme**. It reuses the dark menus, panels, editor controls and toolbox palette while the schematic page, canvas margin and symbol preview use white. Schematic ink, wire strokes and selection accents use the light-canvas colors for contrast.
- The PCB workspace offers the same preset in its theme menu. Its white canvas and board plotting surface use the existing light plot, guide and selection colors. The schematic and PCB theme choices are stored in their existing separate settings.
- Passed 39 focused Windows tests, including switching, restoring both theme settings, existing wires, and schematic and PCB preview colors. Native PCB tooltip checks timed out across all four themes. The offscreen theme and popup-contrast selection passed all six tests. Inspected the native example circuit in `artifacts/dark-with-white-canvas.png`.

## 2026-12-09 - DS3231 Module (ZS-042)

- Added the separate **DS3231 Module** under Components → Module. The existing **DS3231 RTC** stays available. Preview and placement share the same component-side drawing. It follows the nominal 38 × 22 mm board and 44 × 22 mm envelope with its fitted left header. The blue board has shaped corners, three visible holes, the RTC and EEPROM packages, the component and solder-link markings, and contact positions at 2.54 mm pitch. Mounting hole positions are visual references from the matching board photo. [Dimension drawing](https://5.imimg.com/data5/SELLER/Doc/2024/10/456332516/ZO/PB/RA/1225448/ds3231-module.pdf#page=4), [Top-view photo and pinout](https://dctrl.fi-b.unam.mx/~salva/Curso_AIDA_TIVA%20enero%202022/Docs_CIBM_SEIC/Info_RTR_DS3231/Diagrama%20y%20foto%20de%20%20Modulo%20ZS-042.pdf#page=2).
- The four bare pads on the right share SCL, SDA, VCC and GND with the six-pin main header. The module uses the existing RTC model. The on-board AT24C32, physical battery and charging circuit are represented by the board reference rather than simulated devices. AVR firmware wrote and read the RTC through each connector side.
- PCB handoff uses a dedicated 1 × 6, 2.54 mm mating socket footprint for the photographed right-angle header, with the module upright. The pass-through nets map to the corresponding six-pin socket pads. Verified the physical pitch and pad ordering with installed KiCad and generated a board with the four pass-through nets.
- The integrated Windows suite passed 48 tests and 10 subtests. Checked both library entries, opened the module preview and placed the board through the Windows application. Inspected `artifacts/ds3231-module.png`.

## 2026-12-09 - Simplify the desktop menu bar

- Removed the top-level Optoelectronics, Relays, Switches, Resistors, Capacitors, Power, Controllers, More and Wiring menus. The Components panel provides the searchable component categories and placement. The main menu bar ends with Help.
- The existing Wiring commands are under **Workspace → Wiring**. **View → Schematic Tools** and the Wiring submenu open the same floating toolbox. Wiring continues to refresh when a plugin or a component design updates its catalog entries.
- Passed 21 focused native Windows tests and 12 offscreen preview and sheet workflow tests. Verified placement from the Components sidebar and the Wiring submenu, and inspected the native menu bar in `artifacts/simplified-menu-bar.png`.

## 2026-12-09 - Update PCB from the simulation menu bar

- Added the direct **Update PCB** action beside Simulation. It opens or raises the PCB workspace and uses the latest schematic, including unsaved edits. The first use places and routes a board through the existing native service. Later uses synchronize the linked board in place. The operation preserves placements and unaffected copper and uses the existing PCB safeguards for affected copper, footprint removal and concurrent file edits.
- Schematic paths and revision-matched recovery snapshots remember their PCB through a local profile link. Older boards can be found through their stored simulation component IDs. When more than one candidate matches, open the intended board in the PCB window. A different schematic gets its own target. Saved schematic copies made through Save As start with their own target for the active session.
- Passed 46 focused tests and 10 subtests. Covered the first creation, in-place updates, saved and recovered schematics, older board discovery and switching schematics. Exercised actual Windows menu-bar clicks to create a board and add a new footprint to the same file. Inspected `artifacts/update-pcb-menu-bar.png` and `artifacts/updated-pcb-window.png`.

## 2026-12-09 - Exclude individual components from simulation

- Added **Exclude from simulation** to the Properties of each selected component. It is unchecked by default, commits on click, participates in Undo and Redo, and is saved in the native workspace. The simulator omits the checked part and wires directly connected to its terminals. Included branches continue to use the existing connectivity rules.
- Controller selection and independent circuit partitioning, firmware loading, runtime controls and live DC preview use the active simulation circuit. Changing the active circuit invalidates a loaded firmware session through the existing circuit-edit workflow. Edits confined to excluded parts do not invalidate it.
- The schematic and PCB retain the full design, including the original wiring. Browser schematic export retains the parts and wires and drops the desktop-only checkbox.
- Passed 97 focused tests and 10 subtests. Verified native checkbox clicks with a wired voltmeter. Checking the box removed its 5 V live DC reading and unchecking restored it, while the meter and both wires stayed on the canvas. The real AVR test passed with the switch included, excluded and included again. Inspected `artifacts/exclude-from-simulation.png`.

## 2026-12-09 - Desktop release check

- Reviewed the pending desktop changes from the sheet, wiring, component library, toolbox, theme, PCB handoff and simulation-exclusion work. The frontend, backend and engine checkouts matched their respective upstream branches. The desktop release contains source, resources, tests and project documentation.
- Fixed a PCB association issue found during review. Save As and imported schematic copies now keep separate PCB targets after reopening or recovery. The regression tests generate boards for three copy workflows and verify that the original board bytes stay intact.
- Verified 34 focused release tests and built the Python wheel. The broader Windows offscreen run passed 629 tests and 12 subtests. It skipped 37 optional external KiCad checks after standalone DRC calls stalled, and set aside two window-size assertions that reproduced offscreen on the published baseline. Those two tests and the routing sidebar test that failed offscreen passed in the native Windows rerun. The focused native rerun also passed the support dialog and both simulation-exclusion workflows. The AVR regression checks real firmware through a bounded execution request so it does not depend on the arrival time of a live GUI frame.

## 2026-12-09 - Component captions and supply bars

- Added immediate **Show designator** and **Show value** controls to component Properties. Both default to checked in new and older schematic documents. Explicit saved choices, caption offsets, pin label settings and uncommitted form edits are preserved. Changes participate in Undo and Redo and leave the active simulation circuit intact.
- The 3.3V, 5V, 12V and VCC symbols use a bar with their voltage or net caption beside it. The canvas and Wiring icons share the bar geometry. The value follows the symbol through rotation and flips. The original wiring pins and named-net rules are preserved, including the ground symbols. A stock rail displays its net caption once, with a separate designator or label when the user supplies one.
- Verified actual Windows checkbox clicks and inspected the schematic and Properties panel in an isolated profile. The focused suite passed 88 tests. The native caption and wiring selection passed all 17 tests. Coverage includes saved visibility, caption dragging, Undo and Redo, rotated and flipped rails, bar strokes and wiring anchors.
- The broader Windows run passed 636 tests and 12 subtests. It skipped 37 optional KiCad tests after repeated delays in standalone DRC. One dock-hover test timed out in the ordered suite, passed in the separate native rerun, and reproduced the same timeout on the pre-change source.

## 2026-12-09 - Output port arrowheads

- Ended the schematic output port stem at the first arrowhead. The second arrowhead stays in its original position with a clear gap between the tips. The wiring anchor stays at the start of the stem.
- Passed 31 native Windows tests for the arrowhead gap, wire attachment, Wiring and Schematic Tools, component previews and captions.

## 2026-12-09 - Input port arrowheads

- Reversed both input arrowheads to face left. The stem runs from the existing left wiring anchor to the first arrowhead. The second arrowhead has a clear gap from the first and the right-hand stem is removed. The schematic, preview and tool icons use the same geometry.
- Passed 32 native Windows tests covering the revised glyph, saved input wiring, output port arrowheads, Schematic Tools, previews and captions.

## 2026-12-09 - Terminal nodes, canvas rotation and Wire tool

- Component pins and named connectors now show small filled terminal nodes. Boxed chip symbols draw straight leads to their original anchors. Explicit junctions use a slightly larger node, and No Connect continues to show an X. Existing pin IDs and mouse hit areas are preserved.
- Tapping Space rotates the selected schematic components clockwise, once per press. **Edit → Global parameters** persists the step in whole degrees from 1° to 359°, with a 90° default. Right or middle drag still pans with a selection, and Space+drag pans without one. Native saves retain exact angles. Browser and engine projections snap to the nearest quarter turn to satisfy their existing schemas.
- **View → Schematic Tools → Wire** enters crosshair mode. Start at a terminal, existing wire or open canvas, then click to place bends. Connect to a terminal or wire, or double-click to leave an open end. Right-click commits through the last placed point and returns to selection. Escape cancels the draft. Open ends are saved as explicit junctions, with each drawn wire committed as one undoable edit.
- Verified native Windows Space presses, a persisted 45° step, undo, and wires following rotated pins. Inspected a native RS-485 module capture with straight pins and a Wire-tool connection to a named connector. The broader run passed 648 tests and 17 subtests, skipped 37 external KiCad tests, and reproduced the previously confirmed dock-hover timeout.

## 2026-12-09 - Resizable named net flags

- The right, left and bidirectional flags in Schematic Tools start compact. Select one and drag the node on the right edge to change its width. Resizing an unnamed flag opens the inline net-name field. Double-click inside a flag to edit it again. Enter saves and Escape cancels.
- The name is drawn inside the flag and the outline grows to fit longer names. The left wiring node and the compact rotation pivot stay fixed during resize. Matching names still link case-sensitive nets across sheets. Native saves and Undo preserve the authored width. Browser and engine data omit the display width.
- Checked all three shapes in a native Windows window, including drag-to-name, the internal text and a fixed terminal while resizing. The regression tests cover keyboard isolation, shrink and grow, Undo, reopened files and existing wire attachments.
- Reopening a workspace and changing tools discard unfinished flag edits. Double-clicking the resize node also opens the editor when it overlaps a compact flag at low zoom. The final Windows regression passed 94 tests and 15 subtests. The earlier broad run skipped 37 external KiCad checks and reproduced the existing dock-hover timeout. Its low-zoom flag failure passed after the resize-node fix.

## 2026-12-09 - Schematic grid, page theme, colors and images

- **View → Schematic Grid** chooses lines or dots and one of six spacings, with a 1.25 mm dot grid by default. Choices are saved in the local profile. **Dark with White Page** uses a white sheet inside a dark canvas and dark controls. The separate full-white canvas theme remains available.
- **Edit → Schematic colors** edits the local profile for symbols, ICs, semiconductors, power, ports, labels and default wires. The built-in profile uses red symbol strokes, distinct IC and semiconductor colors, blue labels and green wires. The editor has color pickers and a reset. Authored symbol colors and saved nondefault wire colors still apply.
- **Schematic Tools → Image** places a movable illustration beside a component. Select an image to copy it. Paste a copied or external clipboard image directly onto the sheet. Image edits are undoable and follow the active sheet. On save, referenced PNG assets are deduplicated under `images/` beside the workspace. Save As copies the referenced files. Recovery stages them locally, and browser and simulation data exclude the annotation placements.
- Inspected a combined native Windows capture with the line grid, white sheet, dark surroundings, distinct colors and an image. Focused tests cover grid settings, theme changes, palette customization, image placement, copy/paste, movement, undo, recovery and Save As.

## 2026-12-10 - Finished schematic display and image verification

- Copy, Paste, and Duplicate keep image sizes and group spacing, including selections that contain both components and images. Group edits use one Undo step. Copying one image also puts its pixels on the Windows clipboard. Cancelling the image picker clears the placement crosshair.
- Physical connectors use the connector palette. Switches, relays, and robotics parts use general symbol colors. **Wire Appearance** shows the active profile color and can restore it without changing the existing stroke width. Explicit wire colors are saved in the workspace.
- All 69 focused native Windows tests passed and the Python wheel built. Checked the color settings dialog, saved grid and theme settings, the Windows image clipboard, and Save As followed by reopening a native workspace. Inspected `artifacts/white-page-grid-colors-images.png`.
- The broader Windows run passed 688 tests and 17 subtests. Four PCB tooltip checks timed out while waiting for the tooltip window. The same four timed out on published commit `16972c7` and passed offscreen. The broader offscreen run passed 708 tests and 17 subtests, with three window sizing or layout checks that all passed in a native rerun. Both broader runs skipped 37 optional external KiCad checks.

## 2026-12-10 - Net flag text, sheet border, save on close, and YD N16R8

- The right, left, and bidirectional net flag editors use the sheet background and resolved label ink. Native tests place all three tools from Schematic Tools and verify the rendered text while typing and after Enter on a white sheet.
- Click empty canvas and use **Show border** and **Border inset** in Sheet properties. The double frame lines and division ticks follow the sheet theme. The inset defaults to 3 mm and can be set to 0 mm at the paper edge. Each sheet saves its own settings, and the title block has a separate visibility control. Native inspection and PNG export confirmed the frame can be hidden with the title block visible.
- Saved native workspaces and PCB project manifests save edited content on close by default. **Edit → Global parameters → Show save prompt when closing saved projects** restores the dialog. Edited untitled work, circuit-only JSON, and standalone KiCad boards still prompt. Workspace writes check file revisions under a shared lock before publishing assets or replacing the file. A closing save conflict leaves the workspace open with recovery available. Clean restart restores file ownership when the saved file and recovery revisions still match.
- **YD-ESP32-S3-N16R8 (Simulation + PCB)** uses the manufacturer's GPIO mapping, the existing actual ESP32-S3 firmware model, and 44 mapped through-hole pads. It uses the V1.3 reference CAD's 25.00 mm row spacing, 2.54 mm pitch, 3.81 × 1.9812 mm copper, and 1.2192 mm round drills. Pad 1 is a rounded rectangle with a 0.15 corner ratio. The other pads are horizontal ovals. KiCad round-trip checks cover geometry and connected ground pads. Physical fit has yet to be checked. The 25.40 mm mechanical drawing was published with V1.4. [Manufacturer pinout](https://github.com/vcc-gnd/YD-ESP32-S3#yd-esp32-s3-core-board) · [V1.4 hardware revision](https://github.com/vcc-gnd/YD-ESP32-S3/commit/140c7dec454a003dc59f12cdd263943b0c9c5c0d)
- ESP-EMU booted real MicroPython and drove GPIO4 while an Uno ran concurrently. A 16 MiB padded merged image also booted. The generic ESP32-S3 simulation compile default is in use. Full flash and PSRAM behavior and a cold Arduino N16R8 profile build still need verification.
- The final native Windows selection passed 152 tests and 15 subtests, including KiCad 10, PCB printing, saved-workspace conflicts, and the requested UI paths. The wheel includes the new model and 44-pad footprint. A test profile launched and exited cleanly. In the earlier offscreen run, three layout checks failed and passed in Windows reruns. The clipped PSRAM captions were corrected and passed the final run. The offscreen run emitted Windows printing diagnostics, and the native printing tests passed.

## 2026-12-11 - Schematic export and filename preferences

- **File → Export** saves the complete active schematic sheet as PDF, PNG, or JPEG. The save dialog allows browsing to any folder and editing the filename. It opens in the saved project's folder or Documents for an untitled project. Exports retain the sheet frame, title block, and illustrations. PDF uses the sheet dimensions and vector drawing. PNG and JPEG include the schematic grid and have a 4096-pixel maximum edge.
- **Edit → Global parameters → Export filename pattern** offers `{project}_{ddmmyy}`, `{ddmmyy}_{project}`, and a custom pattern with a live preview. The filename suggestion uses the computer's local date. The local profile saves the selected mode and the last valid custom pattern.
- Verified all three formats using the Uno Blink example in native Windows Qt. The PDF labels are searchable, and both raster formats include the grid. All 58 focused Windows tests passed, covering format signatures, changes to the save location and filename, custom pattern validation and reload, cancellation, complete active-sheet bounds, and illustration rendering.

## 2026-12-11 - Schematic print preview and printing

- **File → Print Preview** shows the active schematic sheet on one page. **File → Print** and **Ctrl+P** open the native printer dialog. The shared renderer centers the drawing inside the printable area, starts in the orientation that matches the sheet, and uses the printer and paper settings selected in the dialog.
- Preview and print use a white sheet with the schematic frame, labels, and any visible title block and illustrations. The print renderer reuses the export scene snapshot and preserves text proportions across printer resolutions.
- Opened and canceled the Windows printer dialog and printed the Uno Blink example through Microsoft Print to PDF. The driver produced a readable one-page landscape document. Verified the real Qt preview renders one page for the active sheet and preserves the editor selection.
- Passed 78 focused Windows tests covering the File menu, printing, export, sheet selection, schematic appearance, and workspace handling. Python compilation and `git diff --check` passed.

## 2026-12-11 - PCB Design menu location

- Moved **PCB Design** from **Tools** to **Service**, below **Model Development**. The action opens the existing PCB workspace for the active circuit. Updated the README and the native menu and footprint workflow tests to use the new path.
- Passed 44 focused Windows tests, including opening the PCB workspace from the Service menu and using an edited footprint in PCB Design.

## 2026-12-11 - Automatic schematic title-block dates and revisions

- Made **Date** and **Revision** read-only in sheet properties and the sheet settings dialog. A new sheet starts at revision 0 with its local creation date. A legacy sheet keeps its recorded values and can use the project file's modification date when the date is missing.
- Count committed schematic changes by sheet. Each added, removed, or changed component, wire, or image advances the revision by one. A change to page metadata advances it by one more. Undo and Redo also count the changes they apply. Existing text revision labels continue with a numeric suffix such as `A.1`. Save, reopen, print, and export use the current stamps.
- Verified an edit of two components and one wire moves revision 2 to 5, and only the affected sheet changes. Verified read-only fields, draft retention, legacy dates, undo and redo, and save/reopen. The exported PDF displayed the same date and revision as the saved workspace. Passed 99 focused tests and 15 subtests. Python compilation and `git diff --check` passed.

## 2026-12-11 - Schematic paper-size controls

- Added dimensions in millimetres to the schematic paper-size list. Preset names such as **A4 (210 × 297 mm)** retain their saved paper IDs, with orientation controlled separately. The **Custom** entry shows the current dimensions.
- Removed visible Width and Height inputs from **Sheet properties**. For **Custom**, **Edit custom size** opens the existing **Sheet settings** dialog with editable Width and Height. Preset choices also hide those fields in the dialog.
- Passed 44 focused Windows tests covering preset labels and orientation, the Custom editor, precise dimensions, saved sheet reload, revisions, and export. Python compilation and `git diff --check` passed.

## 2026-12-11 - Schematic pin connection cues

- Hid idle terminal dots on placed components and symbols. Pointing at an unwired terminal shows a connection cue for that terminal during ordinary selection, click-to-click wiring, and the Wire tool. Completing or canceling the wire clears the cue.
- Kept terminal hit areas and snapping independent of the paint state. Explicit junction dots, No Connect crosses, and terminal nodes in standalone library previews remain visible.
- Inspected idle and targeting renders of a wired MAX485 schematic. Passed 79 focused Windows tests covering hover cues, click and drag wiring, rotated ports, live pin state, junctions, No Connect, and schematic export.

## 2026-12-11 - Compact GND stem

- Halved the standard three-bar GND stem from 24 to 12 scene units. The floating Schematic Tools icon uses the same geometry. The canvas bounds and caption follow the shorter symbol, and the original pin and rotation pivot preserve wiring on saved sheets.
- Inspected the toolbox icon and upright and rotated canvas renders. Verified the fixed pin, half-length stem, and original bar widths and spacing. All 44 focused Windows tests passed.

## 2026-12-11 - Schematic selection highlights

- Selected symbols, components, wires, junctions, and captions use a theme-aware amber highlight along their existing artwork. Custom strokes receive the same highlight, and selected image pixels are tinted while preserving image transparency and the original asset. Replaced the dotted selection frames with these paint changes.
- Group selection highlights each object, and selected net flags show their resize handle. Highlight colors are resolved for the canvas. Saved schematic colors and geometry supply the original appearance on deselection.
- Inspected a mixed selection on dark and white schematic pages. Passed 116 focused Windows tests, including pixel checks for outline-free highlights, restored colors on deselection, transparent images, and net-flag editing. Python compilation and `git diff --check` passed.

## 2026-12-11 - Schematic drag snapping

- Component dragging now uses the configured **View → Schematic Grid** spacing. The dragged component anchors to a grid intersection, and all items in a group move by one common offset. A mixed group dragged by an image uses a selected component as its anchor.
- Clicking selects without moving the component. Escape restores the initial positions, and releasing a drag commits one edit. Wired groups retain attached terminals and translate manual wire bends with the components.
- Passed 106 focused Windows tests, including two grid resolutions, exact saved positions at fractional zoom, Undo, save/reopen, mixed component and image groups, canceled drags, and attached manual routes. Verified a bounded group offset near the schematic coordinate limit.

## 2026-12-11 - Red No Connect marks

- Changed the **No Connect** X to red in the floating **Schematic Tools** window and on unused schematic pins. Each location chooses red for its own background, including the dark toolbox alongside a white sheet. The X keeps its red ink when the component is selected.
- Passed 69 focused Windows tests, including the toolbox icon, placing and clearing a mark, and rendering the red X on dark and white sheets. Python compilation and `git diff --check` passed.

## 2026-12-11 - Desktop release verification

- Reviewed the schematic editing, preview, print, export, workspace saving, and N16R8 footprint changes for release. The staged package consists of source, tests, documentation, and native footprint data.
- Save-before-replace now checks the loaded workspace revision. A conflict keeps the external file intact and leaves the current edits open. Updated the preview and runtime checks to distinguish persistent document metadata from live state and the canvas pin cues.
- Built the Python wheel and compared all 243 included package files against the source snapshot. The extracted wheel opened Uno Blink in an isolated profile. Verified the packaged N16R8 model and 44-pad footprint mapping, Python compilation, and `pip check`.
- Passed 101 focused native Windows tests, including print and export, the workspace conflict regression, N16R8 pad mapping, and a real KiCad round trip. The broad offscreen run passed 779 tests and 17 subtests. Its three layout checks passed in a separate native Windows rerun. The broad run skipped 38 external KiCad cases after the unrestricted run was stopped during DRC.
- Checked the staged paths for generated files and credential signatures and ran `git diff --check`. The frontend, backend, and engine branches matched their live upstreams.

## 2026-12-12 - White schematic output

- Schematic PDF, PNG, and JPEG export and print now share a white paper palette. The output resolves schematic drawing colors against white while the editor keeps its selected display theme. The separate **Workspace → Export canvas PNG** command uses the same white palette and captures the visible viewport.
- Verified white PDF, PNG, JPEG, viewport PNG, and print-to-PDF from Dark and High Contrast. PCB output leaves blank paper areas unpainted across its view themes. All 73 focused native Windows tests passed, including theme restoration, raster artwork, viewport crop, vector PDF, and print preview. Python compilation and `git diff --check` passed.

## 2026-12-12 - Schematic color swatches

- Replaced the hex fields and separate Pick buttons in **Edit → Schematic colors** with a clickable swatch beside each setting. Each swatch opens the Qt color picker with the current color selected. **Restore Defaults** updates the swatches, and **OK** saves the profile.
- Inspected the compact dialog in Dark and Light. All 65 focused Windows tests passed, including swatch rendering, picker cancellation, restoring defaults, and saving the selected color.

## 2026-12-12 - Configurable branch junction dots

- Connected schematic endpoints with three or more wire ends show an automatic red dot. The scene counts named wire endpoints, so geometric crossings keep their existing connectivity. One- and two-wire junctions display a cue when targeted or selected, and standalone junctions show their placement anchor.
- Added the **Junction dots** swatch to **Edit → Schematic colors**. The chosen color follows the local profile into the canvas, print, and export. Selected branches show a small selection outline around their configured fill.
- Passed 118 focused Windows tests and 15 subtests, including three- and four-way junctions, deletion and undo, shared component pins, and explicit joins at crossings. Inspected a T-junction PNG and verified the marker color in the native canvas, PNG, vector PDF, and print drawing. Python compilation and `git diff --check` passed.

## 2026-12-12 - Cancel schematic wiring with right-click

- Right-click on the schematic canvas uses the same cancellation as Esc while Wire is armed or a pin-started wire draft is active. It discards draft bends and restores selection without creating a wire, junction, or undo entry. Double-click in open space still commits an open wire end.
- Passed 58 native Windows tests covering armed Wire, cancellation after placing a bend, pin-started draft cancellation and restart, double-click completion, and wire context menus. Python compilation and `git diff --check` passed.

## 2026-12-12 - Solid schematic wire preview

- Draft wires use a solid accent stroke while drawing or dragging a segment. The stroke stays solid when the canvas theme changes.
- Verified continuous preview pixels before and after switching themes. All 35 focused native Windows tests passed, and `git diff --check` passed.

## 2026-12-12 - Snap schematic wire drawing to the grid

- The wire preview and committed drawing snap free starts, clicked bends, and open ends to the spacing in **View → Schematic Grid**. Connections retain the exact pin or existing wire attachment. Orthogonal and 45° routing align automatic bends where the endpoints allow it.
- Native workspace files preserve the new route using the existing bend coordinates or routing bias. Changing the grid applies to new drawing gestures and leaves the saved routes in place.
- Passed 98 focused native Windows tests and 15 subtests. The gesture tests cover preview, click and drag completion, off-grid attachments, and reloading saved routes. Also verified 2,700 automatic routing cases across all six grid spacings. Python compilation and `git diff --check` passed.

## 2026-12-12 - Transparent schematic symbol bodies

- Schematic bodies now let the grid and underlying artwork show through in every theme. The same appearance applies to built-in components, custom drawings, imported KiCad shapes, and the drawing used for printing and exports. Outlines, labels, and live LED or display details remain visible. Library fill data is retained for authoring.
- Passed 129 focused native Windows tests. Inspected a rendered schematic with ESP32-S3, MAX485, and an imported symbol. Verified that artwork beneath a formerly filled KiCad shape shows through in PNG, PDF, and print output. Python compilation and `git diff --check` passed.

## 2026-12-12 - Softer schematic canvas and clearer grid

- The two dark themes with light schematic backgrounds use a warm off-white surface and neutral gray grid. Dark with White Canvas extends the grid past the sheet. Dark with White Page keeps the dark area outside the sheet.
- Zoomed-out views space the drawn grid marks farther apart while snapping uses the selected resolution. The editor keeps the configured dots or lines. Print, preview, PDF, and image exports continue to use a separate pure-white paper palette.
- Passed 147 focused Windows tests. Inspected both theme renders using the ESP32-S3 demo. At the checked fit scale, the 5-unit snap grid displayed lines 30–31 pixels apart. Verified pure-white output under both editor themes and ran Python compilation and `git diff --check`.

## 2026-12-12 - PCB workspace close and reference image import

- Enabled the PCB workspace's native Windows Close button. It uses the existing save prompt and active-operation checks. The schematic stays open when its PCB workspace closes.
- The Image tool now encodes reference images with the format argument accepted by Qt. Placement embeds the PNG at the selected width and preserves aspect ratio and transparency.
- Passed 74 focused Windows tests. Verified the native Windows Close command with Cancel and Discard, then reopened the PCB workspace from its still-open schematic. The Image tool placed, embedded, and rendered both PNG and JPEG files. A separate PNG round trip preserved the alpha channel. Python compilation and `git diff --check` passed.

## 2026-12-12 - PCB image edge stretch handles

- Selecting a PCB reference image shows four edge midpoints and four corner handles. Dragging a midpoint previews a single-axis stretch in the image's local orientation, including on rotated images. The opposite edge remains anchored. Corner drags scale the image proportionally.
- Release saves the stretch as one undoable board edit. The stored image is resampled as PNG to fit KiCad's single-scale image record. The edit retains transparency, position on the drawing layer, and image identity.
- Passed 58 focused Windows tests, including all four edge drags on a rotated image, live preview, anchored opposite edges, corner scaling, PNG transparency, and exact undo and redo. Confirmed that KiCad 10 could read the resulting board. Python compilation and `git diff --check` passed.

## 2026-12-12 - PCB layer bulk selection

- Added **Select All** and **Deselect All** to the PCB **Layers** tab. Both actions update the available layer checkboxes with a single canvas refresh. With every layer hidden, the canvas shows a prompt to select a layer. Print and export use their separate Plot Layers selections.
- Passed 70 focused Windows tests. The new native regression verified a blank view, restoration of inner copper and user layers, independent print selections, and identical board file contents. Python compilation and `git diff --check` passed.

## 2026-12-12 - Binary SML workspaces and Windows file association

- Save and Save As write `.sml` workspaces with source files, schematic data, and embedded PNG illustrations. The binary container uses a signature, version, bounded lengths, zlib compression, and SHA-256 checksums. The existing atomic write and revision guard protect saved files. A compatible decoder can read the compressed data.
- Open validates the extension, container, supported workspace schema, and embedded images before replacing the active circuit. **File → Import** converts older JSON workspaces and browser circuits into untitled copies. Standalone physical board exchange uses the PCB workspace's KiCad workflow.
- `Register-Sml.ps1` installs the current-user Explorer handler and runs as part of Setup. Registered it on this machine and verified a responsive window opened the selected `.sml` with spaces in its path. Used a separate test profile so the user's recovery data stayed available.
- The broad Windows run passed 144 tests and 15 subtests. The final storage and workspace run passed 81 tests and 15 subtests after bounding asset collection and enabling compact serialization. Cases covered corrupt and incompatible files, embedded images, legacy import, revision conflicts, recent files, and saving and reopening the same workspace. Python compilation and `git diff --check` passed.

## 2026-12-12 - Grouped YD-ESP32-S3-N16R8 schematic symbol

- Added **YD-ESP32-S3-N16R8 (Grouped Pins)** as a separate entry in **Components**. Labeled boxes and pin captions follow the supplied schematic for programming, debug, Modbus, I2S, CD4067, SPI/microSD, PWM, reserved PSRAM, I2C, and native USB. The artwork is built from an independent copy of the original controller definition. Existing projects keep their original symbols.
- The new symbol uses the same ESP32-S3 runtime, 44 physical pad mappings, virtual debug and console terminals, and V1.3 carrier footprint. Role captions describe assignments in the reference schematic. Those functions are configured by firmware. The new symbol identity persists in `.sml` workspaces.
- Inspected both controller symbols on the Windows schematic canvas. All 46 grouped terminal positions align with the 5-, 10-, and 20-unit grids. Verified KiCad round trips and real MicroPython GPIO output alongside a separate AVR firmware instance.
- Passed 81 focused Windows tests and 15 subtests covering library discovery, `.sml` round trips, PCB mappings, KiCad footprint and board exchange, and controller simulation. Python compilation and `git diff --check` passed.

## 2026-12-12 - Resizable schematic sidebar and drawing tools

- Stacked **Components** and **Schematic Tools** in the left sidebar. Each section collapses independently, and the divider shares the available height. Component names and categories scroll vertically and horizontally. The app profile remembers each section's expansion and the last split size.
- Added grid-snapped rectangle, polygon, circle, line, and text tools. The canvas previews the current gesture. Drawings can be selected, moved, copied, duplicated, deleted, and included in an undoable selection edit.
- **Properties** edits line color, width, and style, transparent or colored fill for closed shapes, and text content and font size. Style changes update `schematicDrawingStyle` in local `settings.json` immediately and apply to future drawings. Each sheet keeps its objects and their styles in the `.sml` workspace and recovery. Print and export use the same committed drawing. Runtime, browser interchange, and PCB netlists continue to use the electrical circuit.
- Inspected the Windows desktop layout with all five drawing types and the fill and stroke controls. Verified the drawing gestures, settings after reopening the profile, and the selected fill in a PNG export. Verified drawing-free documents across all five supported circuit schema versions.
- Passed 179 Windows tests and 22 subtests, including sidebar layout, canvas gestures, undo, profile and workspace persistence, and schematic export. Python compilation and `git diff --check` passed.

## 2026-12-12 - Eight resize handles for schematic shapes

- Selecting a rectangle, circle, or polygon reveals four corner handles and four side midpoints. The handles stay usable when zoomed out. Rectangle and polygon corners resize both axes and their side handles resize one axis. Circle handles preserve a true circle. The opposite corner or side stays anchored, and polygon vertices scale together.
- The canvas previews the grid-snapped resize as the pointer moves. Release commits one undoable edit. Esc and right-click restore the original geometry. Saved `.sml` workspaces and printed or exported sheets use the committed outline and fill.
- Inspected the eight handles on all three shapes in Windows Qt. Passed 133 focused tests and 22 subtests including all eight native drags, cancellation, undo and redo, `.sml` persistence, PNG output, and the existing shape placement and wiring gestures.
- The final resize and placement rerun passed all 39 tests. Python compilation and `git diff --check` passed.

## 2026-12-12 - Higher schematic mouse-wheel zoom limit

- Doubled the maximum mouse-wheel magnification on the schematic canvas from 350% to 700%.
- Passed 28 native tests covering Fit Canvas, wheel zoom to the new limit and back to the fitted view, schematic grid behavior, and shape resizing. `git diff --check` passed.

## 2026-12-12 - Caption defaults for new schematic components

- The component list and Schematic Tools use the same placement defaults. New parts show their designator with **Show value** unchecked. GND, protective earth, and analog ground start with both captions hidden. Named supply rails and connectors display the net name.
- The placement choices are stored on the new instances. **Properties** can enable either caption or hide it again. Existing workspaces keep their saved choices, including the display defaults of older records without caption settings.
- Passed 79 Windows tests and 22 subtests. Verified Quick Parts placement, Properties toggles and undo, `.sml` save and reopen, older workspaces, previews, and schematic export. Python compilation and `git diff --check` passed.

## 2026-12-12 - Shorter schematic power stems

- Halved the connection stems on VCC, 5 V, 3.3 V, 12 V, ground, protective earth, and analog ground. The four supply bars now sit 18 schematic units from their terminals. Ground stems are 6 units for GND and 12 units for protective earth and analog ground. The toolbox icons use the shorter proportions.
- Kept the original terminal coordinates and rotation pivots for existing wires. Positioned the protective earth outline to clear the shortened terminal. Inspected all seven symbols on the Windows schematic grid.
- Passed 102 Windows tests, including power glyph geometry, saved wire anchors with rotation and flips, caption placement, power-net behavior, and schematic export. Python compilation and `git diff --check` passed.

## 2026-12-12 - Clean up wire steps when moving schematic components

- Reflow the approach from a moved pin to the existing route. Grid-sized steps collapse to a straight run or a single elbow where the endpoints allow it. Longer authored detours beyond the approach stay in place. Wires whose endpoints move together translate with the group.
- Preview and commit use the same routing calculation with the exact snapped endpoints. The component move and wire bends form one undoable edit and persist in the `.sml` workspace. Explicit pin and junction connections determine the netlist.
- Compared a grounded staircase with its simplified route on the Windows schematic grid. Native drag tests verify a single elbow and a straight run, cancellation, undo and reload, and preservation of the fixed junction and its other branches.
- Passed 134 Windows tests and 22 subtests covering route geometry, component and group drags, wire editing, explicit junctions, workspace round trips, and schematic export. Python compilation and `git diff --check` passed.

## 2026-12-12 - Right-pin input and output connectors in Schematic Tools

- Added **IN (right pin)** and **OUT (right pin)** under **Nets**. Both use mirrored toolbar icons and place the existing named input or output port with its wire terminal on the right of the chevrons. The `.sml` workspace stores the orientation on the normal port instance.
- Inspected both orientations wired to GPIO pins on the Windows schematic grid. Passed 85 Windows tests covering toolbox placement, the right terminal's wire attachment, named-net matching, `.sml` reload, and existing connection tools. Python compilation and `git diff --check` passed.

## 2026-12-12 - Point-to-point schematic measurement

- Added **Measure** to **Schematic Tools → Drawing**. Two clicks show straight-line distance, with exact terminal snapping near pins and free placement elsewhere. A live preview follows the pointer after the first click. Right-click or Esc clears the overlay and returns to selection.
- **Edit → Global parameters** saves the schematic measurement unit as mm or mil in the local profile. The setting updates a visible measurement and loads on the next launch. The overlay is transient and stays outside the circuit, undo history, and schematic output.
- Inspected the Windows ruler overlay and confirmed byte-identical PNG exports before and during measurement. Passed 117 focused Windows tests covering wired-pin snapping, free points, live preview, right-click clearing, the saved unit, and the existing canvas tools. Python compilation and `git diff --check` passed.

## 2026-12-12 - Shift axis lock for schematic measurement

- Hold **Shift** after the first click to project the second point onto the nearest horizontal or vertical axis. Pressing or releasing Shift updates the live preview even while the pointer is still. Holding Shift on the second click keeps the axis-aligned result on the canvas.
- Passed 52 focused Windows tests, including pin snapping, live horizontal and vertical locking, release back to the free preview, and committing with Shift held. Python compilation and `git diff --check` passed.

## 2026-12-12 - Synchronize the desktop component catalog

- The schematic Components panel, Component Editor Library, and Footprint Editor Part selector share the registry's component IDs, names, and displayed categories. Both Model Development selectors switch together through the existing unsaved-draft checks. Successful local saves, imports, and plugin loads refresh the open selectors.
- All catalog entries are inspectable. Schematic-only and virtual components show their catalog symbols and a no-footprint state where applicable. The Footprint Editor uses the PCB planner's eligibility rules and excludes virtual terminals from physical mappings. Catalog items without a compatible symbol-authoring template have a read-only preview.
- The original and grouped YD-ESP32-S3-N16R8 versions load their exact symbols and 44-pad V1.3 footprints. Saved symbol variants based on either layout retain the underlying ESP32-S3 model, the physical pin map, and the verified carrier profile.
- Audited 139 bundled and 13 saved local entries in an isolated copy of the Windows profile. All 152 IDs appeared once in all three selectors and opened matching symbol pins. The footprint pane identified 127 footprint-eligible and 25 schematic or simulation entries.
- Passed 79 Windows tests on the final changes, including exact catalog parity, switching from either editor, canceling a switch with a draft, original and grouped carrier mappings, local variants, and real KiCad preview and PCB updates. The broader run that included real controller firmware passed 93 tests. Python compilation and `git diff --check` passed.

## 2026-12-12 - Symbol Drawing measurement and editing

- Grouped the left rail into Tools, Geometry, and Annotation. The interactive ruler measures a clicked lead or line segment immediately, or shows the distance between two clicked points. It snaps to exact wiring endpoints and nearby line geometry. Shift locks the ruler to an axis, and right-click or Esc clears it. Dashed midpoint guides help position artwork, and the detached drawing omits the generated preview heading over the top pin row.
- The schematic, symbol drawing, and component previews use the same saved grid style and resolution. Symbol Drawing can update the shared grid from its toolbar and uses the schematic ruler unit from Global parameters. Footprint editors follow the shared grid style and retain their physical placement resolutions.
- The drawing inspector edits stroke and fill, exact shape dimensions, path length, and text height. Selecting an electrical terminal opens its lead length, endpoint coordinates, colors, width, display text, name and number sizes, and visibility. Drawing edits support undo and redo. Pin appearance saves with the component variant, preserving its electrical IDs, model and physical pad mapping.
- Inspected the updated native Windows dialog with the grouped YD-ESP32-S3-N16R8. Verified a 1.25 mm measurement between adjacent terminals and saved a variant with edited terminal appearance and all 44 original pad mappings. The broader editor, ruler, schematic, footprint and KiCad regression run passed 166 tests, and the final editor and grid rerun passed 64. Python compilation and `git diff --check` passed.

## 2026-12-12 - Direct symbol pin dragging and line colors

- Drag a terminal by its visible lead or outer endpoint to move it. Drag the inner handle along the lead to resize or across it to move. The drag uses the shared snap grid, rejects occupied terminal positions, and retains the terminal ID and pad mapping.
- The fixed **Line color** and **Lead color** controls are at the top of the properties panel. The selection handles leave the edited stroke visible. The generated body border has its own saved color override, so coloring the body leaves other inherited strokes at their original colors.
- Verified the real color picker and a lead drag in the native grouped ESP32-S3 editor. The body outline, an interior polyline, and a pin lead showed distinct colors. Save and reopen tests covered body and path colors on the placed schematic and through a KiCad symbol round trip.
- Passed 145 Windows regression tests across symbol editing, grid and ruler tools, catalog synchronization, schematic rendering, and KiCad integration. Python compilation and `git diff --check` passed.

## 2026-12-12 - Select symbol pins by their text or lead

- The drawing editor uses the rendered pin name and number geometry to select the associated terminal and show its properties. Captions take priority over overlapping artwork, and clicking or dragging a caption selects the terminal without moving it. A thin underline marks the visible caption of the selected terminal.
- Pin picking includes the full lead and the point where it meets the body. Pin-only drawings now open in Select so the first click can pick a terminal.
- Verified native clicks on left and right pin captions, a name edit through Terminal properties, and selecting pad 13 at the lead/body join on the grouped ESP32-S3. Automated cases also cover a displayed number, overlapping filled artwork, and a pin-only drawing.
- Passed 115 Windows regression tests covering the drawing editor, pin styles, component previews, catalog synchronization, schematic geometry and rendering. Python compilation and `git diff --check` passed.

## 2026-12-12 - Place pins and edit positions from a drawing origin

- Added **Place Pin** for choosing a component terminal and setting its wiring endpoint on the canvas. The preview and commit use the shared snap grid, and occupied endpoints are rejected. The terminal retains its electrical ID and PCB pad mapping.
- Added **Set Origin** and **Reset Origin**. The datum is marked on the drawing, saved with the component, and included in undo and redo. Cursor coordinates and numeric X/Y fields are relative to the datum. The ruler snaps to the datum for measurements that start or end there.
- Press Enter in the selected pin's Endpoint X or Endpoint Y field to place that coordinate exactly. Text X/Y translates the entire text box from its top-left corner while preserving size. Existing shape control-point coordinates still edit the selected handle.
- Added **Lead to number gap** and **Number to name gap** in Terminal properties. Each accepts mm or mil and can reset to Automatic. If the number is hidden, the lead gap sets the distance to the name. Untouched terminals use their original caption placement.
- Verified on the grouped YD-ESP32-S3 in the Windows editor. Placed a terminal, entered a relative coordinate, edited both gaps, and measured 2.5 mm from a datum set on a pin. The save and reopen test covers datum persistence, a moved pin, moved text, and all 44 existing pad mappings.
- Passed 167 Windows regression tests covering drawing, origin and placement tools, schematic rendering, component persistence, PCB mappings, and KiCad integration. Python compilation and `git diff --check` passed.

## 2026-12-12 - Directional resize cursors in Symbol Drawing

- Hovering, pressing, or dragging a resize grip uses the native horizontal, vertical, or diagonal arrow for that handle. Box corners change diagonal when they cross the opposite anchor. Free line and path nodes use the four-way move cursor.
- A visible handle on the selected symbol body can be resized where it overlaps a pin lead. Clicking a lead at an unselected body join still selects the pin.
- Escape cancels the current gesture and returns to Select from both the drawing canvas and inspector. The native check covered directional grips on the grouped ESP32 body, canceling an active resize, and discarding an unfinished polygon.
- Passed 134 Windows regression tests across resize gestures, component editing, cursor preferences, placement, measurement, and schematic rendering. Python compilation and `git diff --check` passed.

## 2026-12-12 - Global symbol center guide styles

- Horizontal and vertical center guides in **Edit Symbol Drawing** default to solid 2 px lines in the theme color. The pen keeps its on-screen width as the drawing zooms.
- **Edit → Global parameters → Symbol center guides** saves the Solid, Dashed, or Dotted style, a width from 1 to 8 px, and a custom or automatic theme color. Changes repaint open symbol editors and load from the user profile on launch.
- Center guides use their configured style where they coincide with the 0,0 datum marker. Verified the default and a custom 3.5 px dashed red style on the native grouped ESP32-S3 canvas, along with the settings dialog and color picker.
- Passed 118 Windows regression tests covering guide rendering, preference persistence, drawing and placement tools, schematic grids, component previews, and workspace closing. Python compilation and `git diff --check` passed.

## 2026-12-12 - Box-select and move symbol pins

- In **Edit Symbol Drawing**, drag a box from empty space across electrical pin leads, then drag any highlighted pin to move the group. The same snapped offset applies to every selected pin, preserving their spacing and lead lengths.
- The editor previews the move on the canvas and blocks a drop if any target overlaps a stationary terminal or falls outside the supported drawing area. One Undo or Redo applies to the whole group. The drawing uses the original pad mappings when saved as a component variant.
- Verified a native Windows drag of three grouped ESP32-S3 pins and a single Undo. Focused tests cover boxing across the shafts, movement through selected pins’ former positions, occupied-point rejection, Escape, and isolated movement of the selected pins. Saved-coordinate validation matches the rendered anchors for virtual terminals.
- Passed 108 Windows regression tests covering symbol editing, save and reopen, catalog synchronization, the original 44-pad mapping, and a KiCad round trip. Python compilation and `git diff --check` passed.

## 2026-12-12 - Maximized schematic print preview

- **File → Print Preview**, **File → Print**, and **Ctrl+P** open the same maximized preview of the active schematic sheet. The native window supports minimize, maximize, restore, and close. The preview offers zoom, fit page, fit width, orientation, and page setup.
- The **Print** button opens printer selection or a PDF save dialog when the system supplies a PDF-only print device. Canceling the destination leaves the preview open. A confirmed job renders the captured sheet with the selected paper layout on a white page.
- Verified both File actions, native Windows window controls, printer confirmation and cancellation, and a one-page test PDF. The PDF-only path also passed acceptance and cancellation checks.
- Passed 77 Windows regression tests covering the File menu, preview and print, PDF and image exports, sheet workflow, and workspace closing. Python compilation and `git diff --check` passed.

## 2026-12-13 - Click-to-replace symbol dimensions and larger typed sizes

- Clicking a length field in **Edit Symbol Drawing** selects its numeric value. Typing replaces the whole number, and Enter applies it with the active **mm** or **mil** suffix. Dragging through part of the field still selects text normally.
- Typed width and height can extend past the current drawing frame. The editor grows the frame when needed and rebases the artwork, origin, and terminal anchors. The expanded frame saves with the component and is included in Undo.
- Reproduced the single-digit failure on the grouped ESP32-S3 body, then verified click-and-type entry from 32.5 × 42.5 mm to 60 × 80 mm in the Windows editor. All 46 real and virtual terminal anchors retained their coordinates.
- Passed 113 Windows regression tests, including mm and mil keyboard entry, the updated frame-size boundary, Undo, and saving and reopening the 60 × 80 mm variant with all 44 pad mappings. Python compilation and `git diff --check` passed.

## 2026-12-13 - Independent symbol pin caption placement

- In **Edit Symbol Drawing**, drag a pin number or name with **Select** to set its position independently of the other caption. The drag follows the pointer between grid lines. Click a caption to open its terminal properties, use Escape to cancel an active drag, and use Undo or Redo for a completed move.
- **Terminal properties** offers a position reset beside each caption field. The component library stores the two optional offsets in symbol units. Model previews, placed symbols with pin labels visible, and schematic output use the saved positions.
- Verified in the native Windows editor that pad 22 on the grouped YD-ESP32-S3 can show its number above the lead and its name inside the body. The variant save and reopen test checks the caption positions on the live and export scenes and all 44 original pad assignments.
- Passed 169 Windows regression tests across symbol gestures, component saves, caption rendering, schematic output, the catalog, PCB mappings, and KiCad round trips. Python compilation and `git diff --check` passed.

## 2026-12-13 - Freeform component symbol drawing

- Suppressed hover tips on the Edit Symbol Drawing canvas and removed its routine instruction banner. The footer continues to show coordinates, active measurements, and the number of points in a path in progress.
- Geometry and text can be created, moved, and resized outside the nominal symbol frame. The point and size controls accept these coordinates. The library, schematic renderer, and export renderer include exterior artwork.
- The generated **Symbol body** can be deleted on its own. **Objects → Select All → Delete** clears the drawing in one undoable edit. Rectangles and other primitives can form the entire visible body. The library preserves automatic lead layout, electrical terminal IDs, and the model binding for that symbol.
- Added font-family controls for drawn text, pin names, and pin numbers. The choices save with the component and render on the schematic. Drawn text retains its family through the KiCad symbol round trip.
- Verified the native Windows editor with a body rebuilt from a rectangle, an exterior line, and Georgia text. Checked Select All, deletion, Undo and Redo, removal of canvas hover tips, and saving and reopening the geometry-based component. Passed 201 Windows regression tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Keep symbol font selectors visible

- Moved **Font family** for drawn text and **Name font** and **Number font** for pins to the fixed top of their respective properties panes. They remain accessible while scrolling through geometry and electrical settings.
- Confirmed the open desktop process started before the font editor was added. The current source controls are available on the next launch.
- Verified native font selection, independent rendering of pin captions, reset, Undo, and component library persistence. Passed 106 Windows regression tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Drawing cursor and right-click finish

- **Edit Symbol Drawing** shows a crosshair over the canvas when a geometry or text tool is active. Right-click finishes a valid polyline or polygon and returns to **Select** with the normal pointer. Right-click also leaves the drag-to-draw tools after placing shapes or text and clears an incomplete path.
- Right-drag keeps panning the canvas. Releasing the drag restores the drawing cursor and leaves any open path ready for more points.
- Verified cursor transitions in the native Windows dialog, including placing shapes, finishing and canceling paths, and panning. Passed 127 Windows regression tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Pin context menu in Symbol Drawing

- Right-click a terminal lead, endpoint, name, or number in **Select** to open **Copy**, **Paste**, **Flip Horizontal**, **Flip Vertical**, **Rotate 90° Clockwise**, and **Rotate 90° Counterclockwise**. Right-drag pans the drawing.
- Copy and Paste transfer lead length, direction, colors, caption fonts, and other presentation settings between terminals. Each flip or rotation uses the wiring endpoint as its pivot. Undo and Redo apply each paste or transform in a single step.
- Pin orientation saves in the component library and renders in the symbol editor, placed schematic, and schematic output.
- Verified all six menu actions in native Windows tests. Rotated a grouped ESP32-S3 pin in the live editor, exercised Undo and Redo, and verified a saved variant with the original 44 pad assignments and the correct KiCad export angle. Passed 170 Windows regression tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Desktop release verification

- Updated the sheet regression to check saved wire rerouting and the footprint editor regression to check the synchronized component catalog. Made the native popup contrast test wait for the exposed workspace and position the test pointer over the tooltip anchor.
- The broad Windows run passed 983 tests and 24 subtests. The catalog check and four popup contrast checks passed on focused native reruns after the test updates. The broad run skipped 39 optional KiCad tests after the installed CLI stalled on board DRC. Four separate checks passed with KiCad 10.0.8, covering pin orientation, symbol rendering, footprint reimport, and PCB preview refresh.
- Built and checked the Python wheel and verified that all 66 staged package files matched it. Python compilation, PowerShell syntax, and `git diff --cached --check` passed.

## 2026-12-13 - Mixed artwork and pin selection in Symbol Drawing

- The selection box and **Select All** select both artwork and placed terminals. Drag any selected object or pin to move the group on the shared grid. Escape cancels a move, and a drop at an occupied terminal position leaves the group in its original position.
- Copy, Cut, Paste, Delete, and Duplicate operate on the selection. Paste duplicates artwork and repositions matching component terminals using a shared offset. A right-click on the selection opens the group commands.
- Deleting a pin removes its graphical placement. **Place Pin** brings it back from the component's terminal list. Undo and Redo apply each group edit in one step. Saved pin placements retain the model and PCB pad mapping.
- Verified a full grouped ESP32-S3 marquee moving its generated body, authored artwork, wire endpoints, and attached labels, with all 44 physical pin lead lengths accounted for.
- Passed 189 Windows regression tests, followed by 58 focused tests after allowing artwork-only groups with a generated body to move freely. Verified the group context menu, movement, and Undo in the native editor. Python compilation and `git diff --check` passed.

## 2026-12-13 - Hide the fixed Symbol Drawing center cross

- **Edit Symbol Drawing** hides the fixed center guides by default, including in profiles saved before the visibility setting was added. The 0,0 drawing origin and its reference axes remain available.
- **Edit → Global parameters → Symbol center guides** includes **Show on the symbol canvas**. The profile retains the guide's line style, thickness, and color for use when it is enabled.
- Passed 88 Windows tests covering the old frame after moving the symbol, the 0,0 marker, guide visibility and style persistence, and the related drawing and selection gestures. Python compilation and `git diff --check` passed.

## 2026-12-13 - Symbol drawing and pin placement defaults

- New drawing geometry uses a `#A00000` stroke and width 1 in symbol drawing units, equivalent to 0.0625 mm. Drag tools preview the same stroke they save.
- **Place Pin** fills inherited caption settings with Arial, black text, 5.76 pt names (0.08 in), and 14 pt numbers. The default lead length is 0.1969 in (5.00126 mm). The placement ghost, properties, and saved edit use the same length.
- Per-pin settings and imported lead geometry take precedence over the placement defaults. A normal Select-mode move uses the terminal's current presentation.
- Passed 130 Windows tests covering the requested stroke and pin properties, placement preview, existing pin styles, Undo, and a component save and reopen. Python compilation and `git diff --check` passed.

## 2026-12-13 - New pin placement and canvas paste

- **Place Pin** starts with **New Pin** selected, even when a terminal was highlighted. Click to add a terminal at the snapped position. Use the **Terminal** list in Place Pin mode to reposition an existing pin. The tool stays active for consecutive placements.
- Right-click a pin and choose **Copy**. Right-click the drawing canvas and choose **Paste Pin** to add a separate pin at the snapped click location. Paste carries the name, lead length, direction, and explicit styling, and allocates a new pin number. Undo and Redo treat each placement or paste as one edit.
- Added pins save with the component, accept schematic wires, and carry no automatic simulation or PCB pad mapping. Project-local KiCad edits preserve the SimuLab-only pins on return.
- Passed 132 Windows editor and KiCad tests, followed by 43 focused Windows tests for pin placement, saved library variants, simulation exclusion, and PCB planning. Python compilation and `git diff --check` passed.

## 2026-12-13 - Bulk properties in Symbol Drawing

- Selecting multiple pins or drawing objects opens a shared Properties form. It shows fields supported by every member and displays **Mixed** for differing values. Length fields follow the editor's mm or mil setting.
- Pin groups can update lead width, length and color, plus shared name and caption styling. Artwork groups can update shared stroke, fill, dimensions, and text properties. Mixed groups expose the fields their pins and artwork have in common.
- A bulk edit saves to the symbol draft as one Undo step and keeps the selection active. Lead changes keep wiring endpoints fixed. Shared dimensions resize each shape from its own anchor. Pin positions and individual number labels remain editable through the selection and single-pin tools.
- Verified native marquee selection, mixed values, unit switching, width reset, fixed wiring endpoints, common properties for mixed selections, shape resizing, and Undo/Redo. Passed 129 Windows tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Drag virtual terminal captions in Symbol Drawing

- In **Select** mode, drag **Debug (virtual)** or **Console (virtual)** to reposition its text. The caption moves independently of its virtual connection point and other labels.
- The selected caption shows a **Reset caption position** action. Moves and resets are undoable, and **Apply Drawing** carries the caption positions into the component library draft.
- Verified actual drags for both service labels, fixed endpoints, Undo/Redo, Reset, and saved-library reload. Passed 119 Windows tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Live artwork moves in Symbol Drawing

- While dragging a drawing object or group, the canvas renders the object at its preview position with its existing stroke, fill, text, and drawing order. Its original position clears during the drag. Valid terminal moves preview the terminal and its captions together.
- The draft updates on mouse release. Escape restores the starting positions, and completed edits remain undoable.
- Verified viewport rendering for single and grouped drags, including movement beyond the original symbol frame, and verified that pin graphics move before the draft changes. Passed 138 Windows tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Save a component under its original library ID

- The Component Editor opens an editable catalog component with its existing name and ID. After **Apply Drawing**, click **Save** to update that library entry. **Save As…** and **Save as Variant** can still create separate components.
- Edits to eligible bundled symbols persist in the local component library under the original ID. Saving refreshes the library selectors and already placed symbols, and retains the existing model, terminal IDs, footprint assignment, and pad mapping.
- Verified **Edit Drawing → Apply Drawing → Save** on the grouped ESP32-S3 in the native workspace, including the live placed symbol and all 44 pads after library reload. Passed 85 Windows tests. A separate check saved and reopened local overrides for all 100 eligible catalog entries. Python compilation and `git diff --check` passed.

## 2026-12-13 - Save symbol drawings on close

- **Close** and the window close control now save changes from **Edit Symbol Drawing**. The dialog commits focused property inputs and completes a valid open path before saving. Closing an unchanged drawing skips the library write.
- Existing components save their drawing under the same local library ID. Other edits in the Component Editor remain in its draft. New component drawings return to the Component Editor draft for the first library **Save**.
- A failed library write keeps the drawing open, shows the error, and allows retry. Verified the close controls, retry after failure, same-ID library reload, and live schematic refresh. Passed 146 Windows tests. Python compilation and `git diff --check` passed.

## 2026-12-13 - Save while editing a symbol drawing

- **Save** sits immediately before **Close**. It writes the current drawing to the library and keeps the editor and its Undo history open. **Close** and the window close control save edits made after the latest successful Save.
- Existing components keep their library ID. Explicit **Save** can create a new component and asks for its name if needed. Repeated saves compare against the last successful save, including after Undo restores an earlier drawing.
- Verified library reload while the drawing window was still open, repeat Save, Undo followed by Close, and adding more pins after the first Save of a new component. Passed 27 Windows component and catalog tests on the final rerun. Python compilation and `git diff --check` passed.

## 2026-12-13 - Smooth pin digits at high zoom

- Pin names and numbers in the symbol editor and schematic canvas render from scalable font outlines with antialiasing. The caption items retain their saved font settings, text, positions, and hit areas. PDF and print output use the native text renderer.
- Verified that a customized pin number at 16× zoom renders with smooth edges and retains its display value, font, size, and pad mapping. Passed 159 Windows tests covering symbol editing, caption movement, and schematic output. Python compilation and `git diff --check` passed.

## 2026-12-13 - Desktop symbol authoring release verification

- Passed 306 Windows tests and 2 subtests covering the changed editors, library persistence, schematic output, runtime, PCB mapping, and installed KiCad round trips.
- Built the Python wheel and verified all 27 changed source files against their packaged contents. Python compilation and the Git whitespace checks passed.

## 2026-12-13 - Ctrl+click selection and timed desktop autosave

- In **Edit Symbol Drawing**, Ctrl+click toggles individual drawing objects and terminals in the selection. The Properties panel can apply a shared stroke width or other common edit to the resulting group in one undo step.
- **Edit → Global parameters → Autosave interval** accepts 1–60 minutes and defaults to 5. A shared timer checkpoints open schematic and code work, symbol and footprint drafts, and PCB project settings. Named files use their existing revision checks. SimuLab writes recovery copies for unfinished or conflicting work, including active KiCad pad edits made inside SimuLab.
- Restore symbol drafts with **Recover Symbol**, footprint drafts from the **Open** button's right-click menu, and PCB drafts with **File → Open Recovery**. The regular schematic recovery remains available on startup.
- Passed 136 Windows symbol and settings tests, 59 footprint and PCB integration tests, and 13 focused autosave tests on the final rerun. Python compilation and `git diff --check` passed.

### Release verification

- The timer waits while a Save or Discard confirmation is open. Windows tests verified both choices and confirmed that the timer leaves the file revision alone during the prompt.
- Passed 183 Windows release tests and a 30-test autosave and close rerun after the prompt fix. The rebuilt Python wheel matched all 11 changed source files. Python compilation and the Git whitespace checks passed.

## 2026-12-14 - Stray virtual terminal dots in Symbol Drawing

- The two dots beside **CD4067 MUX** in the saved grouped YD-ESP32-S3 symbol came from the Debug and Console virtual terminals. The shared symbol renderer now omits idle preview dots for virtual terminals. Their captions and active schematic connection cues remain available, and physical terminal markers still render.
- Reproduced the unwanted dot in a Qt rendering test before the fix. Verified the corrected drawing against a copy of the saved grouped symbol, including both caption labels, active endpoint cues, and a physical pin marker.
- Passed 110 native Windows tests covering Symbol Drawing, component saves, and the grouped board, plus 13 focused checks covering schematic connections and real AVR debugger execution. Python compilation and `git diff --check` passed.
- The broad offscreen run passed 1,025 tests and 24 subtests, skipped 41, and reported failures in 17 cases, including four teardown errors. All 17 passed on a native Windows rerun. Optional KiCad integration was disabled in the broad run.

## 2026-12-14 - Minimize Edit Symbol Drawing

- Enabled the native **Minimize** button and system menu command alongside **Maximize**. Restoring the window brings back the open drawing and its Undo history.
- Verified Windows Minimize and Restore on the dialog opened from Component & Footprint Editors, including the minimized title bar and an unsaved drawing edit. Passed 81 native Windows tests covering symbol editing, component saves, and periodic autosave. Python compilation and `git diff --check` passed.

## 2026-12-14 - Schematic port sizing and portable library ZIPs

- Schematic **Properties** now has **Port symbol scale**, **Port text scale**, and **Port stroke scale** for ports, net labels, flags, and power symbols. Each setting saves per item, defaults to 100%, and appears in print and PDF. The wire attachment stays fixed through resizing, rotation, and flips. Right-click one or more wires and use **Edit Wire Appearance** to change their thickness.
- The main menu now includes **Library → Export**, **Import**, and **Share**. Export saves a ZIP that contains the bundled catalog, saved symbols and overrides, managed and local footprints, and saved PCB assignments. Local assignment paths are rewritten to the destination profile during import. Imported symbols appear in the palette and affected placed symbols refresh without discarding the open schematic draft.
- Import validates the ZIP and checks for conflicts before publishing files. It reuses identical saved entries and protects existing differences. Share saves the same ZIP, copies the file to the clipboard, and opens its folder. Executable plugins and external KiCad installations are outside the archive. Standard KiCad footprint IDs remain references.
- A read-only export of the active profile restored 14 saved component designs and 25 local footprints into a separate profile. All 23 managed KiCad footprints retained their exact bytes. Archive tests also verified an external assignment after moving its footprint, simulation and PCB planning with the imported symbol, and rollback followed by a successful retry after an injected write failure. Passed 51 native port and print tests.
- The final native integration selection passed 201 tests and 22 subtests. A separate nine-test rerun covered the menu actions, port appearance, and inline flags. Python compilation and `git diff --check` passed.

## 2026-12-14 - Date suffix for Library export

- **Library → Export** suggests `simulab-library_ddmmyy.zip` using the local date. Custom filenames receive the same suffix once, before `.zip`. The replacement prompt checks the final dated filename.
- Passed 39 library, filename, and native menu tests. Verified that declining replacement preserves the dated ZIP. Python compilation and `git diff --check` passed.

## 2026-12-14 - Library operation confirmations and email sharing

- **Library → Export**, **Import**, and **Share** display a completion dialog and show errors in a warning dialog. Export shows the saved path. Import reports the installed entries after the palette refreshes.
- **Share** asks for one recipient email address. On **Send**, SimuLab builds the dated ZIP and submits it as an attachment from the default account in classic Outlook on Windows. The mail task runs in the background and shows success only after Outlook accepts submission. The dialog distinguishes Outlook submission from mailbox delivery.
- Passed 61 Windows tests covering the library menus, filename and ZIP handling, and the Outlook transport. Verified the three native completion dialogs and tested the actual mail script in installed Windows PowerShell against an isolated Outlook substitute. The tests used simulated mail submission.

## 2026-12-14 - Heavier input and output ports

- Input and output ports now default to 190% symbol and text scale. Their chevrons and stems use an approximately 8.2-unit stroke, matching the saved SDA pin lead on the grouped ESP32-S3 drawing. The inspector shows the effective defaults and retains per-port overrides.
- Rendered the saved SDA symbol and the enlarged ports side by side from a read-only profile. Native schematic and paper rendering use the same scales around the original wire attachment point, including rotated and flipped ports.
- Passed 136 native Windows tests and 22 subtests covering port size, persisted overrides, wire attachments, print rendering, and simulation connectivity. Python compilation and `git diff --check` passed.

## 2026-12-14 - Enlarged Nets, Wiring, and Parts tools

- All Nets tools now use 190% symbol and label defaults with a stroke that matches the 8.2-unit controller lead. The right-pin connectors use the same style, and explicit port settings still apply. New differential pairs have 152 units between labels to clear their enlarged captions.
- Default wires use an 8.2-unit stroke while drawing, on the canvas, and in PDF. Junctions and No Connect marks are larger. Saved wire widths, routes, terminal locations, and net membership are preserved.
- Enlarged the stock short link, voltage probe, test point, both resistor styles, and the 104 capacitor around their existing terminals. New images place with a longest edge of 228 units and preserve their aspect ratio. Saved image dimensions and authored symbol designs are retained.
- Rendered all 20 tools in a native paper preview. Verified differential-pair caption clearance, fixed wire endpoints, and both default and explicitly authored PDF vector widths.
- Passed 238 native Windows tests and 22 subtests across the schematic tools, wire editing, image placement, print rendering, stock and authored symbols, and circuit connectivity. Python compilation and `git diff --check` passed.

## 2026-12-14 - Enlarged Power tools

- VCC, 5V, 3.3V, 12V, ground, protective earth, and analog ground now use the same 190% symbol and caption sizing as Nets tools. The power strokes match the 8.2-unit standard wire width. Supply captions follow the horizontal bars with clearance for the thicker stroke, including on flipped and rotated symbols.
- Verified all seven symbols in a native schematic and paper render. The wire anchors, rail behavior, and saved appearance overrides remain intact.
- Passed 122 native Windows tests and 22 subtests across the Power tools, schematic editing, print rendering, and connectivity. Python compilation and `git diff --check` passed.

## 2026-12-14 - Mouse-directed 90° schematic wires

- New 90° wires use the first clear pointer movement to choose whether the first segment runs vertically or horizontally. Moving up from GND and then left to a wire gives one elbow and connects at the target attachment. Both click and drag capture short deliberate moves and ignore pointer jitter below five viewport pixels.
- The preview and saved wire use the same elbow. Explicit waypoints let the next leg choose its direction independently, and a draft with no observed motion uses the existing grid-based route. The circuit stores the bend in the existing routing fields.
- Reproduced the midpoint dogleg and the short-drag direction mismatch in native Qt tests before the fixes. Passed 152 Windows tests covering both route directions, preview and reopened geometry, explicit waypoints, junction connectivity, and related schematic tools. Python compilation and `git diff --check` passed.

## 2026-12-14 - Global grid resolution and component editing shortcuts

- **Edit → Global parameters → Grid resolution** saves a choice from Standard through 40× finer in the local profile. It subdivides the current schematic, symbol, footprint, and PCB editing grids. Fine mode enables Snap by default in the two footprint editors, and each editor respects an explicit local Snap choice.
- The finer schematic grid applies during placement, movement, wire drawing and stretching, and resizing. When a wired component is dragged close to a horizontal or vertical alignment, the moving pin can land at the exact coordinate of the fixed pin, including between grid lines. This removes the short wire step without changing which terminals are connected.
- The **Components** context menu opens **Edit Symbol Drawing**, focuses the selected part in **Edit Footprint**, or opens **Edit Mapping** with the schematic symbol on the left and the package on the right. A replacement footprint and pin-to-pad mapping take effect from **Save**, and **Cancel** preserves the current assignment.
- Symbol editing now covers 11 additional stock resistor, switch, relay, and capacitor variants through the existing pin and model validation. The verified library saves retain each variant's model and PCB terminal identities.
- Passed 88 native Windows component, mapping, footprint, and library regression tests. The PCB selection passed 67 tests, including four installed KiCad placement checks. The exact off-grid port alignment also passed a focused native rerun after the snap threshold was changed to follow viewport zoom.
- Passed the combined 354-test Windows run across schematic, symbol, footprint, and PCB editing, including real KiCad copper editing checks. Python compilation and `git diff --check` passed.

## 2026-12-14 - Dedicated footprint drawing window

- **Components → Edit Footprint** now opens **Edit Footprint Drawing**, a separate modeless window with a wide canvas, pad inspector, and native minimize and maximize controls. It loads the selected part's assigned or stock footprint. Supported KiCad pads open directly in the editor, with full-footprint editing available through **KiCad Edit**.
- The dedicated window and Model Development share the current footprint draft. Opening the drawing keeps any unrelated symbol draft intact. Closing it returns the footprint pane to Model Development. The app's autosave interval still checkpoints open footprint work to recovery, and a canceled close keeps the drawing available for editing.
- Native **Save** stores the footprint and pin-to-pad mapping as the selected component's PCB assignment and retains the current undo history. **Save As** and **Export KiCad** remain available. KiCad **Save Copy** verifies the new local copy and updates the assignment while preserving the source file. The committed KiCad geometry becomes the starting point for the next editing history.
- Passed 143 Windows tests across component and footprint editors, timed autosave, and the Components menu. Coverage includes native Save and undo, close and reopen with an unrelated symbol draft, and an installed KiCad Save Copy with the source held unchanged. Python compilation and `git diff --check` passed.

## 2026-12-14 - Arduino IDE examples and prototype projects

- Imported all 81 sketches from the installed Arduino IDE 2.3.10 Examples tree. **File → Example** lists them by Arduino category and retains the five existing SimuLab demos. The canonical `examples` directory has one project folder per sketch, with original `code`, a native workspace in `schematics`, and a vector schematic PDF and lesson notes under `documents`. Wheel and portable application packaging use this same project tree.
- Added detailed, electrically modeled symbols and PCB mappings for a 10 kΩ potentiometer, TMP36, regulated ADXL335 breakout, Memsic 2125, Parallax PING))), piezo pickup, Lumex 8×8 LED matrix, 4N35 optocoupler, IRF520 MOSFET, and 1N4007 flyback diode. Sensor changes and piezo taps preserve the active MCU session. Serial Monitor can append LF, CR, or both.
- Included 69 exact-source firmware images for immediate AVR execution and recorded the board, compiler, and hashes in each example. The 12 hardware-required examples identify unsupported hardware in the menu and project notes. The importer preserves a verified image when the source and board still match.
- Included 57 PCB starter projects with validated pin mappings. Complete routed files and fabrication packages are provided for Blink and Fade. The other starter projects give students component packages and nets to place and route.
- Validated the existing **PCB Design → Fabrication → Gerber + Drill** command with installed KiCad 10.0.8. Blink and Fade routed carriers passed DRC with no violations or unconnected items. Each package contains the PCB project, PCB PDF, nine Gerber layers, a Gerber job, and an Excellon drill file.
- Passed 88 Windows tests for the library, runtime devices, serial instruments, and PCB editor. The installed wheel opened all 81 Arduino projects and five existing demos. All 69 bundled firmware images advanced at least 32,000 genuine MCU cycles from their packaged circuits. Native interaction checks also covered piezo taps, matrix positioning, the isolated output, and motor flyback.

## 2026-12-14 - Dedicated 3D simulation workspace

- **Service → 3D simulation** opens one resizable native window with foldable Models, Scene objects, Properties, and Communication panels. Place a model from the catalog or drag it onto the 3D floor. The canvas supports orbit, pan, zoom, fitted camera presets, object picking, and Shift-drag placement. The scene supports undo, redo, independent playback, and PNG export.
- Added eight articulated model folders under `resources/simulation3d/models`. The catalog includes the generic and Universal-style 6-DOF arms, uArm Metal, Dobot Magician, conveyor, humanoid, and two-wheel and four-wheel cars. The Qt-free model and playback modules support joint angles, moving belts, and differential-drive poses.
- **Add from schematic** binds supported schematic components to the 3D scene. The Schematic Simulation and Schematic Tools menus reuse the existing firmware sessions and instruments. Communication supports Wi-Fi or LAN through TCP, a serial port, and a wired schematic Serial Monitor using versioned newline-delimited JSON.
- Saving writes a scene manifest and one folder per model definition. ZIP export and import preserve those folders and their model definitions. The global timer checkpoints open 3D scenes using revision-checked project saves and a portable recovery ZIP.
- Passed 67 Windows tests across the new feature and existing simulation, Service menu, autosave, and PCB workflows. Passed 17 focused tests after the final sidebar and project-import checks. Inspected all eight models in the native Windows window and verified that the built wheel contains every model folder and the serial dependency.
- Genuine ATmega328P firmware drove the schematic car and its matching 3D pose. The wired Monitor carried a 3D humanoid command and a return acknowledgment. TCP and serial used software loopbacks. Physical hardware testing and vendor-specific robot protocols require separate verification.

## 2026-12-14 - Desktop release validation

- Excluded KiCad project preferences and lock files from Git and example packages. The wheel and source archive keep the shared schematic, layout, and fabrication files. The staged byte audit verified 352 sketch, firmware, schematic, PDF, and fabrication files against the working copy.
- Started all 69 bundled Arduino firmware images through the actual AVR runtime. Blink and Fade each passed the installed KiCad design-rule check with zero violations and zero unconnected items.
- Passed 351 native Windows tests for 3D, Arduino examples, library export and import, Outlook submission through a test substitute, and the schematic, footprint, and PCB editors. Python compilation, Node syntax checks, and the staged whitespace check passed.
- Verified all 81 example manifests, 57 PCB starters, eight 3D definitions, and the serial dependency in the wheel. The package filters also rejected injected private KiCad preferences, lock files, and hidden files during release checks.

## 2026-12-14 - Camera and voice demonstrations for 3D simulation

- Replaced the open floor grid with solid, low-contrast tiles and seams. Mobile examples open with room for movement, and the car view pans when the car reaches its outer area.
- Added the articulated puppy to the model catalog. **File → Example → Dog robot demo** plays an original synthesized bark, approaches a calibrated biscuit, backs away faster from a raised stick, and returns to wait after the stick is lowered or removed. The same cues can be rehearsed without a camera.
- Added **Humanoid robot demo** with camera pose retargeting and new head, shoulder, and hip controls. Added **Robot car demo** with camera hand gestures and offline Windows English speech commands. Stale driving cues expire, and switching or closing the scene releases capture. Example identity survives scene saves and ZIP export.
- `Setup.ps1 -Live3D` prepares the optional camera runtime and versioned MediaPipe models. Both models are installed and checksum-verified in the current desktop profile. The editable checkout and Python wheel were checked. Portable EXE camera support still requires verification.
- Passed 66 native Windows tests. Prerecorded OpenCV and MediaPipe input drove the car and 14 humanoid joints through the real Qt preview and playback. Synthetic prop input covered biscuit/stick calibration, and the native rehearsal verified retreat, barking, and return. The installed Windows recognizer recognized all five command words from a test WAV. Physical camera, microphone, and audio output were left for live verification.

## 2026-12-15 - 3D demo release checks

- Camera startup checks for cancellation before opening the device and releases it immediately if the request ends during device opening. Tested both paths with controlled camera and detector substitutes.
- Passed 99 native Windows tests after the fix, including 3D examples, camera and speech controls, Arduino example loading, serial instruments, and circuit runtime regressions. Python compilation, dependency checks, and staged whitespace validation passed. The generated bark is the only media asset added to the repository. The MediaPipe detector files stay in the local profile.

## 2026-12-15 - Interactive puppy in 3D scenes

- The puppy's behavior now follows the model into any regular scene. **Run scene** starts the bark and jaw animation and opens the local camera and microphone through **Puppy controls**. The same behavior is used by the Dog robot demo. **Stop** releases the inputs and resets the scene pose and bark state.
- The local Windows English recognizer listens for **“puppy stop”**. It cuts off the active bark and keeps the puppy quiet for that run. A raised hand or a hand moving toward the camera at shoulder height starts a bounded retreat. The puppy finishes backing away even after the hand leaves view. Biscuit and stick calibration remain available, and **Raise hand** and **Quiet puppy** provide rehearsals without capture.
- Kept motion and voice state out of saved scenes. Regression coverage uses the real 3D window to drop a puppy, run the scene, silence its bark, trigger its retreat, and confirm that stopping restores its saved pose. The Windows regression passed 99 tests and 2 subtests. The package contains the puppy model, bark sample, and input modules. Python compilation, dependency validation, and `git diff --check` passed.
- The current Windows microphone initialized, and the camera delivered a frame. The native recognizer accepted generated audio of the full command and ignored the standalone words, an unrelated phrase, and the bark sample. A live check with someone speaking and gesturing remains pending.

## 2026-12-15 - Live humanoid pose tracking in 3D scenes

- **Run scene** starts the local camera for a humanoid placed by dragging it into an ordinary scene or by opening the humanoid example. The preview shows the tracked pose. The humanoid follows the visible head, arms, and legs while the scene runs, holds the last reliable angles when landmarks disappear, and restores the saved pose on **Stop**. A mixed puppy and humanoid scene uses the same camera feed for both models.
- Upper-body tracking works when the hips are out of view. Two zero-default elbow swivel controls let either hand follow a sideways wave above its shoulder. Shoulder-angle smoothing uses the shortest rotation across the ±180-degree boundary. Older scenes with the original bundled humanoid render with the revised joints while keeping their stored model assets and scene poses intact.
- Verified camera startup, a 640 × 480 preview, and camera release on Stop on this Windows machine. Native tests exercised a dropped humanoid, an overhead raise, a chest-up wave on either side, and shared-camera tracking with a puppy. Passed 103 Windows tests and 2 subtests, checked the updated rig and input code in the wheel, and passed Python compilation and `git diff --check`. A live test with someone waving remains pending.

## 2026-12-15 - Face-operated sliding gate example

- Added **File → Example → Face-operated gate**. **Run scene** starts a local camera preview. **Register face** saves a cropped PNG of the single visible face under the app data directory at `3d-input/faces`. Bundled OpenCV YuNet and SFace models detect and compare faces locally. Starting the camera alone saves no images, and enrolled samples stay outside scene projects and ZIPs.
- Added a stock gate model with fixed posts, an enclosure, a motor housing and a leaf that slides into a side pocket. Added reusable position-controlled linear movement to the model renderer. The gate starts closed, slides open on a registered face, waits three simulation seconds at full opening, and closes automatically. A continuously visible registered face does not reopen the gate until it leaves and returns.
- Passed 111 Windows tests and 2 subtests, including the native example menu, registration control, rendered opening, hold and close timing, persistent-face lockout, and restoration of the closed pose. Verified the actual webcam preview and release on Stop. The wheel includes the gate, the face model files, and their licenses. Python compilation, dependency validation, and `git diff --check` passed.
- Replayed photographs through the real detector, registration button, and native 3D window. Registration wrote a local crop, the unrelated face left the gate closed, and a different image of the enrolled face opened it. The measured full-open hold was 2.99 seconds before automatic closing.

## 2026-12-15 - chiching Fak stone door example

- Added **File → Example → chiching Fak** with a full-screen frontal view of a carved stone door. The fixed masonry hides both leaves as they slide away from the center. **Esc** returns to the editor, and **F11** reopens the presentation.
- On the first **Run scene**, the door demonstrates one opening and closing with different heavy-stone sounds for each direction. Subsequent **chi ching fakh** and **chi ching bondh** commands open and close it. A voice-opened door holds its position until a close command. **Stop** releases the microphone and resets the demo.
- The native scene regression covers the full-screen view, startup cycle and sound events, voice-command routing, a long open interval, Escape, and microphone release on Stop. Inspected the presentation at 1920 × 1080 and verified the geometry closed, partially open, and fully open.
- Added the optional Bengali voice runtime and the `Setup.ps1 -BengaliVoice` installer for a checksum-verified Sherpa-ONNX model in the local app profile. Prepared the model on this machine and verified microphone startup and release. The production voice path recognized four generated Bengali recordings of the two commands individually and as one open–close–open–close stream. It ignored four other speech samples and both stone sound effects.
- Passed 127 Windows tests and 2 subtests across SimuLab regressions. The final focused run passed 17 native and speech tests, including a direction reversal that starts at the visible position. Verified the door, audio, presentation, and speech modules are in the wheel. Python compilation, dependency validation, and `git diff --check` passed.

## 2026-12-15 - Gate surveillance camera and RTSP stream

- Added **File → Example → Gate surveillance camera** with a sliding gate, a tiled approach and a fixed IP camera facing a flat entrance. The separate perspective preview uses the physical camera's lens position. The saved gate opening control changes what the stream shows.
- **Run scene** starts a local RTSP server and displays a copyable address. The service binds to the preferred IPv4 interface and streams the rendered 640 × 360 picture at 10 frames per second over RTP/JPEG. It supports RTSP TCP interleaving and UDP unicast, limits concurrent clients and retains only the newest frame. **Stop** or closing the scene releases the listener.
- Passed 132 Windows tests and 2 subtests. Inspected the native preview and verified with FFmpeg that TCP and UDP clients on this host decode fresh frames from the running scene through its Wi-Fi IP. Python compilation, dependency validation and `git diff --check` passed.
- Left the verified scene and its LAN RTSP listener running on TCP 8554. Second-device playback remains unverified. The Windows Domain firewall blocks unsolicited inbound traffic by default and manages exceptions through Group Policy. Playback from a peer requires the network administrator to allow inbound TCP 8554 for the host, or an existing applicable rule.

## 2026-12-15 - Desktop 3D demo release verification

- Prepared the Desktop `main` release with the interactive puppy, live humanoid pose tracking, face-operated gate, Bengali stone door, and gate surveillance camera. The sibling SimuLab repositories had clean working trees when checked.
- Re-ran the Windows 3D, UI, autosave, serial instrument, and runtime selection with 132 tests and 2 subtests passing. Python compilation and dependency validation passed. Verified thirteen demo files in the built wheel byte for byte and checked the face models and licenses against their pinned upstream revisions. Local enrollment samples, speech model caches, and verification executables were outside the release files.

## 2026-12-15 - Two-hand camera control for chiching Fak

- **Run scene** starts the camera and Bengali microphone together. The stone presentation shows a local two-hand preview. Once the startup demonstration finishes, holding both hands apart opens the leaves and bringing them close together closes them. The original Bengali commands use the same door motion, including from the full-screen view.
- Reused the installed MediaPipe Hand Landmarker with two-hand detection in this mode. The reusable gesture controller measures separation relative to palm size, corrects for frame aspect ratio, and requires a stable position before issuing a command. Losing sight of a hand cancels a pending gesture, and a held gesture does not repeatedly override a voice command. **Stop** releases both devices. Preview frames are not saved.
- Verified a physical webcam delivers frames and releases on Stop. Replayed hand images through the real MediaPipe detector, common camera worker, and full-screen scene and observed both opening and closing. Passed 140 Windows tests and 2 subtests, including native gesture and voice routing with an active camera. A person making both gestures in front of the live camera remains to be verified.

## 2026-12-19 - Desktop 0.2.0 autosave, device sync and startup updates

- Edit > Global parameters > Editor offers 10 seconds, 30 seconds and 1-60 minutes. The seconds setting migrates existing whole-minute preferences. The shared timer checkpoints the workspace, component and footprint editors, PCB and 3D scene. Untitled and revision-conflicted work keeps its recovery path. A real Qt timer saved an added resistor after 10.04 seconds.
- Edit > Global parameters > Git sync stores a device-local repository and independent interval. Tools > Sync designs now checkpoints open edits and checks Git. The application waits for incoming files before loading the component library or restoring work, then checks for saved changes in the background. A successful close waits for pending uploads and checks once more. Canceling close leaves the timer running.
- The reusable Git transport uses an isolated bare cache, bounded noninteractive Git and a normal push against the fetched parent. The sync service compares files to a per-repository baseline. Both versions of concurrent edits go to Sync conflicts. Incoming changes wait until startup to replace active designs. Ordinary replacements and deletions are backed up separately. Failed uploads leave the last common revisions intact for retry.
- The sync policy includes saved or opened SML workspaces, the current recovery document, managed designs, drafts, libraries, board files, scene models and schematic images. External SML links stay on the registering device. Profile settings, personal camera data, support archives, compiler files and update logs stay outside Git. Sketch source travels with the workspace. See README.md for data limits and profile boundaries.
- Created the private GitHub repository `sudipchakraborty/simulab-data` and enabled 30-second autosave and upload checks on this Windows profile. Uploaded 58 files (2,011,457 bytes) and verified a byte-identical download into an empty temporary profile. A native two-profile test against a disposable bare Git repository verified a timed save and upload, a clean close in 0.25 seconds, a second-device final upload and restoration of both components on the first device. Both profiles ran on this PC.
- Interactive launches check the official software repository separately from the design repository. A stable version increase offers Update now or Later. Later is logged under `updates/history.jsonl`. Installation waits for the normal close, checks the approved revision again and restarts. The editable checkout must have a clean main branch that can fast-forward. Wheel installations use pip. Checkout-local Windows folder builds preserve their previous build during an update. Standalone copies need a replacement build folder.
- Verified 30 Git transport tests and 19 distinct updater tests. Disposable editable and wheel installations both updated and restarted using a local release fixture. A temporary PowerShell builder verified frozen-folder preservation and rollback. No upstream software release, code commit or code push was performed.
- The final desktop regression run passed 117 tests and 2 subtests, including the workspace-close prompt, global settings, file menu, two-profile sync behavior, conflict handling, genuine AVR and ESP32-S3 firmware and runtime checks. The combined count with the transport and updater tests is 166 tests and 2 subtests. The initial close-prompt test found an unrelated checkbox after tabs were introduced. It now selects the named close preference explicitly.
- The installed editable package and the wheel both report 0.2.0. Verified all 11 changed Desktop Python modules against the wheel, inspected both Global parameters tabs with native Windows Qt, and passed compileall, pip check and whitespace checks. The remote data revision a875971f6e4af257addebdef528bb20998b7458b matched all 58 local files. The official upstream check found no newer software version.
- The Windows package test exposed a legacy SML case. First open adds missing title-block dates and revisions, so a second device could mistake a clean project for an untitled recovery. Matching now accounts for those automatic fields while keeping other differences as unsaved work. All 21 close and sync UI tests passed after the fix, including the additional legacy test, bringing the distinct regression count to 167 tests and 2 subtests.
- Rebuilt and verified both packages after the fix. The Windows executable ran against two separate temporary profiles and a bare repository. It uploaded both files at exit, downloaded both on startup, restored the original SML as a named project and retained the component. Installed the tested folder under `dist/SimuLabDesktop` and kept the previous build in `dist/SimuLabDesktop-previous-20261219`. Verified the installed executable hash and all changed Python modules in the wheel. The ignored staging folder under `artifacts/sync-0.2.0/dist` contains the earlier test build.

## 2026-12-19 - Desktop 0.2.0 publication checks

- Rechecked 92 tests covering autosave, sync, update handling and editor shutdown before publication. The 11 changed Python modules matched the built wheel, and all 58 managed design files matched the private repository byte for byte.
- Reviewed the 22 source, test, metadata and documentation files for the Desktop main branch. Generated builds and private design files remain outside the source commit. Backend, engine and frontend were clean and matched their live upstream branches.
