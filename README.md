# SimuLab Desktop

Native Python/Qt circuit studio with modular components and genuine AVR / ESP32-S3 firmware execution. Python owns the application, documents, canvas and editor. A private local Node process runs the imported MCU/device engines; there is no embedded browser.

## Run

Double-click **`SimuLab-Desktop.cmd`**, or use:

```powershell
.\Setup.ps1
.\Run-Desktop.ps1
```

Source installation requires Python3.11+ and Node.js24+. Setup installs Qt Essentials into a private `.venv`. Arduino CLI and installed cores are needed only to compile custom source. Reference images work offline without a compiler, account or backend server.

The Windows folder build is **`dist\SimuLabDesktop\SimuLabDesktop.exe`**. Keep its whole folder together. It includes Python/Qt and simulation assets; Node remains an installed dependency. Rebuild with `Build-Desktop.ps1`. Build output is Git-ignored.

```powershell
.\.venv\Scripts\python.exe -m simulab_desktop --example uno-blink
.\.venv\Scripts\python.exe -m simulab_desktop path\project.simulab.json
.\.venv\Scripts\python.exe -m simulab_desktop --plugin plugins\green_indicator.py
```

## Native workspace

- Choose a part from the component categories on the right side of the main menu bar, then click its position on the canvas. Esc cancels placement. **More** opens the remaining library categories.
- Click a part in the Components list or on Hardware to open its schematic preview beside the mouse pointer. The preview flips where needed to stay on the screen. Click the canvas background or close the preview to dismiss it. Ctrl+wheel zooms inside the preview.
- Double-click a library component or drag it onto Hardware. Select a placed part and use **Apply parameters** in the right-side **Properties** panel to save its changes.
- Use the midpoint arrows to hide **Components** or **Properties** and free that side of the canvas. Hover at the corresponding canvas edge to reveal the restore arrow. The **View** menu also opens either panel.
- Click a pin, then another pin or any point on an existing wire. Drag from a wire to a pin or another wire to make a branch. Double-click a wire to add a junction. Its right-click menu also offers **Add junction here** and **Start branch here**. Crossings require an explicit connection. Esc cancels pending wiring.
- Drag a rectangle for group selection. Move/rotate/copy/paste/duplicate/delete through the Hardware context menu. Ctrl+C/V/D and Delete work on Hardware; source fields retain text shortcuts. Circuit edits have Undo/Redo.
- SimuLab fits the whole canvas on startup. Use **View → Fit Canvas** (Ctrl+0) to fit the current sheet and its artwork again or **View → Fit circuit** to focus on the components. Scroll to zoom. Pan with right-button drag, middle-button drag, or Space+drag. A stationary right-click opens the context menu.
- Open the detached IDE from **Editor → Internal Code Editor** or **View → Code Editor**. The right dock is dedicated to Properties. The explorer adds, renames, or removes files. Type or press Ctrl+Space for local C/C++ and Arduino suggestions, including names from the workspace. Build and Run use the same compiler and firmware engine as the main window.
- Use **+** below Hardware to add a sheet, select its tab to display it, and use **Sheet settings** to rename or resize it. Sheet dimensions use canvas units.
- Place **Input Port**, **Output Port**, or **Bidirectional Port** from **Wiring**. Wire each port to a local endpoint and set the same **Net name** in Properties to connect them electrically within or across sheets. Names are case-sensitive. The direction indicates the intended signal flow.
- **Wiring**, at the end of the main menu bar, also places Junction, 5V, 12V, GND, and VCC. Matching rail labels share a net across sheets. In Desktop simulation, the default **5V**, **12V**, and **GND** symbols supply their named voltages on undriven nets. An explicit source takes precedence. Use **DC supply** to set an adjustable voltage or to drive a custom-named rail.
- Set **Lead length** in Properties to extend a component's drawn terminals on the schematic. **Edit → Wire routing** chooses Straight, 90° bends, or 45° bends. Right-click a wire or a group of selected wires and use **Edit Wire Appearance** to change color and width.
- **Edit → Unit** sets the shared millimetre or mil display default. **View → Cursor** offers a small crosshair or a crosshair across the canvas. Drag the legend and value separately on Hardware, or right-click a component for rotation and flip commands.
- Give a component a **Designator** prefix such as **L?** or **U?** in Model Development. New placements receive unused references. **View → Reannotate** renumbers references across the circuit in sheet and visual order. PCB updates use the assigned schematic references.
- **View → Theme** switches between Dark, Light, and High Contrast. **Support → Submit support report** collects details and selected files in a ZIP in the app's local `support-reports` folder.
- **File → Open** opens a SimuLab workspace or circuit JSON. **File → Import** opens the same formats as an unsaved copy. **Recent** remembers the last ten files opened or saved. **Example** opens bundled Uno, Nano, Mega, S3 and component-lab workspaces. Use **Save As** in File to choose a new destination.
- **Service → Model Development** opens Component Editor on the left and Footprint Editor on the right. Select a group in **Library** or use **Search** by name, ID, or category to find a component and view its assigned or catalog footprint. Drag the divider to resize the panes. Use the title bar to minimize or maximize the window, and choose the menu entry again to restore it.
- On the left, **Appearance** sets the symbol size, body style, and colors. **Edit Drawing** lets you add lines, rectangles, ellipses, triangles, polylines, polygons, and text over existing artwork. Drag from empty canvas to select several drawing objects and move them together. Corner and edge midpoint handles reshape the selection, and the cursor shows the available edit. Select a pin to change its lead length while retaining its connection point. **Apply Drawing** updates the draft. **Save to Library** updates an opened local symbol, and **Save As** creates a separate entry.
- **Pins** edits each terminal's caption, side, and position along the edge. Enter a percentage measured from the top or left, or choose **Auto** to position terminals by their order. The original electrical pin IDs stay connected. Use **Save as Variant** to make your own copy of a built-in component.
- Choose **RGB LED (common cathode)** from **Library** to start with a frameless red, green, and blue symbol. The three LED anodes are **R**, **G**, and **B**, with a shared cathode **K** labeled **GND**. Wire the common cathode to your circuit return. PCB Design defaults to the Kingbright WP154A4SUREQBFZGC package and accepts an explicit override for a different part.
- On the right, **New** creates a SimuLab footprint and **Open** loads a SimuLab or KiCad footprint. Click a pad on the top view to select it, or drag to reposition it. Use the pad inspector for exact dimensions, drill size, angle, pitch, and edge gap. Add, duplicate, and remove pads from the toolbar. Choose **Outline** to set the fabrication body and stroke width. Use **Update Mapping** to assign the footprint and pad numbers to the component.
- For a KiCad footprint, **Edit Pads** opens its pad list, editing canvas, and geometry inspector. Drag pad handles to resize or drag from empty canvas to select and move several pads. **Duplicate Geometry** makes a standard pad with the selected dimensions and default fabrication layers. **Original View** shows the KiCad plot. **Save Copy** writes a separate KiCad file and retains mappings for pad numbers that still exist. Use **KiCad Edit** for imported outline artwork or complex padstacks. In symbol drawing and footprint editing, wheel zooms towards the pointer, middle-drag pans, and **Fit** restores the view. The chosen grid covers the editable canvas.
- **Import KiCad** on the left browses installed symbol libraries or opens your `.kicad_sym` file. Search for a symbol, preview its drawing, and select its unit and body style when available. **Use Symbol** puts it in the editor and **Save to Library** adds it to the **KiCad** category in Components. Imported symbols support schematic wiring and PCB layout. Simulation requires a SimuLab electrical model.
- The right pane previews a saved symbol's declared KiCad footprint when it can resolve it. **KiCad Library** also browses installed footprints and imports a custom `.pretty` folder or `.kicad_mod` file. Imported footprint copies are shared with **Tools → PCB Design**. Review the pin and pad numbers and choose **Update Mapping** to save the assignment. A connected pin stack is suggested only when the selected footprint contains every pad in the stack.
- A multi-unit import creates a component from the selected unit. Other units have independent PCB references. The browser identifies drawing approximations and unsupported geometry for the selected symbol.
- **Import KiCad Folder** reads symbol libraries and footprint files inside a selected directory. It adds editable symbols to the local library and imports verified footprint copies into the PCB library. Reimporting the same source retains your edits. For a proposed package, confirm **Update Mapping** before using it in PCB Design.
- **KiCad Edit** opens a working copy in a local KiCad project. In KiCad, open Symbol Editor or Footprint Editor and choose the item in **SimuLab_Edit**. Save the changes in KiCad, then choose **Import Changes** in SimuLab. Review the returned draft before saving the component or assigning the footprint. For a whole board, **Edit in KiCad** opens the native board and SimuLab refreshes its preview after KiCad saves.
- In **Edit Drawing**, select a rectangle on the canvas or choose **Symbol body** from **Objects**. Drag a corner or edge midpoint, or type an exact coordinate. Applying a body resize saves the outline with the terminal anchors at their existing locations.
- **Assign Model** creates a separately saved variant from a KiCad symbol by linking its terminals to a compatible SimuLab model. A drawing without a compatible model remains available for schematic and PCB work.
- **Update Mapping** saves the physical footprint and pin-to-pad mapping as the component's default for **PCB Design**. Set individual bindings in a PCB project to choose a different package for a specific instance.
- **Tools → PCB Design** opens the PCB workspace. Minimize or maximize it from its title bar, and choose the menu entry again to restore it.
- On Windows, `./Run-Desktop.ps1 -PcbProject "C:/path/to/board.simulab-pcb.json"` opens a saved PCB directly in SimuLab. The launcher also accepts a `.kicad_pcb` board file.
- **Routing Defaults** saves preferred trace width and copper clearance to the board's KiCad Default net class. KiCad applies these settings when routing new traces.
- The controls below the canvas provide Build, Run code, Pause, Stop, and Reset. Build compiles the current multifile C/C++ source, and Run code builds or starts its code-owned image. The status bar shows a thin build progress line with the current compiler stage and percentage. Output shows errors and cache results. Stop invalidates pending automatic starts.
- With Arduino CLI 1.5, standard ESP32 builds share verified board core archives across Desktop profiles. Edited code still compiles and links. The Build / events log identifies core reuse and exact firmware reuse when each occurs.
- **Simulation → Compiler target** selects the build profile. The firmware source appears in the status bar.
- Right-click an AVR controller and choose **Load Intel HEX firmware…**. Right-click an ESP32-S3 controller and choose **Load merged flash BIN…**. Assign an image to each controller and use **Start controllers** to run them together. Each controller must be on an electrically separate circuit, including separate named ports and power rails. **Simulation** also provides manual loading and the reference images. **Start image** runs a single image. Firmware assignments stay in the session and follow their controller across circuit edits. The compiler and oscilloscope operate on one controller at a time.
- Simulation → Execution speed selects maximum throughput (default) or real-time pacing. CPU work yields between bounded slices and live rendering is limited to30Hz. Time comes from actual CPU cycles.
- Add Serial Monitor and wire AVR RX→D1, TX→D0, GND; S3 uses CONSOLE→CONSOLE. Debugger uses DEBUG→DEBUG. Double-click the instrument to open its panel. UART/registers come from actual firmware. Double-click a switch for live input.
- Save native workspaces to retain source files, sheets and ports. **Workspace → Export circuit JSON** creates a single browser circuit with named connections resolved into explicit junctions. Recovery and layout live under `%LOCALAPPDATA%\SimuLabDesktop`; override with `--data-dir` or `SIMULAB_DESKTOP_DATA`. Credentials and firmware binaries never enter document JSON.

### Optoelectronics, switches, relays, and resistors

- **Optoelectronics** contains single-colour LEDs, multi-colour LEDs, addressable pixels, infrared devices, displays, and the **LDR (photoresistor)**. Unlit LED dies are grey. Active dies and pixels show their emitted colour. Ordinary LEDs use configurable forward voltage, on-resistance, and a visible-current threshold. The WS2812B decodes timed firmware output on supported AVR targets.
- The **LDR** is a two-terminal variable resistor. Change **Illuminance (lux)** in Properties and apply it. Increasing the illuminance lowers resistance, so a wired voltage divider changes both its measured voltage and the value seen by a controller's ADC.
- Search **Bi-colour** in **Components** to place the red/green LEDs. On the **2-pin** part, pin **1** positive lights green and pin **2** positive lights red. Use a series resistor. On **common cathode**, connect **K** to return and drive **R** and **G** through separate resistors. On **common anode**, connect **A** to positive and pull **R** and **G** toward return through separate resistors. Each variant has a datasheet-backed Kingbright reference footprint and pin map.
- **Switches** contains latching SPST, SPDT, DPDT, and toggle switches. Double-click to change their position. Hold the push-to-on actuator to close its contact. The **Magnetic proximity switch** is a two-terminal normally open reed contact. Double-click it to move the magnet near or away, or set its initial state with **Magnet near switch** in Properties.
- **Relays** contains 5 V SPDT and DPDT bare-coil relays, a normally open 12 V SPST bare-coil relay, and the 5 V driver module. **Power → DC supply** adds an adjustable, ideal ground-referenced source for the coil circuit.
- A supported circuit with a **DC supply** and no microcontroller runs a live steady-state preview. For a basic LED loop, wire supply **POS** through a resistor to LED **A**, then through the button from LED **K** to supply **NEG**. Hold the button cap to complete the loop. The preview supports resistors, ordinary LEDs, switches, relay contacts, and DC meters.
- **Resistors** contains compact zigzag and IEC rectangular symbols with short wireable leads and the same configurable linear DC resistance.
- **Tools → Create PCB from Simulation** places the circuit and routes it using the local PCB engine. New boards and their settings are saved in the desktop profile's `pcb` folder. The **Footprints** panel lists the packages and off-board connectors. A stock 5V or 12V rail and GND can use a generated two-position external power connector. Its voltage and pad numbers appear in the operation details.
- **Board → Update PCB from Simulation** opens the populated layout for editing. If the selected project already exists, confirm **Yes** to update that project. Use **Board → Create PCB from Scratch** for an independent blank board. **Footprints → Place Footprint** accepts a `.kicad_mod` or SimuLab footprint file and lets you assign named nets to its pads.
- Right-drag to pan. The hand cursor appears during the drag and the pointer returns on release. Left-drag a footprint or straight track to move it. The connected copper preview updates while you drag. While holding a footprint, tap **Space** for a 90° clockwise turn. Board changes are checked and saved in-process. A rejected edit restores the saved layout. **Edit → Undo** and **Redo** apply to saved edits in the current sheet session.
- Use **Draw Track**, **X**, or **Route → Route Between Pads** to draw copper. Choose the layer, width and bend in the sidebar, then click a starting pad, any corners, and a same-net pad. **V** arms a through-via and **Backspace** removes the last corner or via. Right-click to return to the pointer. **Escape** cancels tools or selection. **File → Exit** closes the PCB workspace.
- Use **Select** and drag from empty space to select a group. Drag the selection to move it, use **R** or **Shift+R** to rotate, and use the **Edit** menu to copy, paste, or delete. Right-click to clear the selection. Click board text or a footprint label to move it, and drag the handles on selected artwork to resize it.
- Choose a drawing layer, then place lines, polylines, rectangles, circles, arcs, polygons, text, reference images, and dimension marks with the crosshair. Hold **Shift** to constrain the drawing and **Ctrl** to draw a rectangle or circle from the centre. Type `help` in the bottom **Command** field for drawing and editing commands in millimetres.
- Add a sheet under **Sheets** or double-click a sheet to open its independent layout. **Title block** edits the drawing information used in print and PDF. Drag the sidebar divider to resize it or click its midpoint arrow to hide or restore the tools. **View → Theme** saves your preferred PCB appearance. **View → 3D View** opens a rotatable preview of the outline, drilled holes, copper, and silkscreen layers for boards with a closed outline.
- For a **Copper Pour**, click the boundary vertices and press **Enter** or double-click to close the polygon. Choose the copper layer, net, and clearance in the dialog. SimuLab stores the filled zone and refreshes its own pours when copper or footprint geometry changes. **Fabrication → Refill Copper Pours** refills them on demand. **Check Board Locally** reports connectivity, clearance, outline, and track and via dimensions. **Board → Open Full Board Editor (KiCad)** opens the same file for advanced editing and manufacturing checks.
- The stock **YD-ESP32-S3 V1.4** carrier has two separate 22-pin rows on 2.54 mm pitch, 25.40 mm apart. To replace an older header assignment, select the board in **Footprint Assignments**, select **Use Catalog Footprint**, and update the PCB. Check the existing copper in KiCad before replacing a routed footprint.
- **File → Page Setup** sets the paper, orientation, and scale for **Print Preview**, **Print**, and **Export PDF**. **Gerber + Drill** explicitly runs the optional KiCad fabrication exporter. The interactive canvas displays unrouted guides.
- Under **Footprint Library**, import a KiCad `.pretty` folder or a single `.kicad_mod` file. Select a simulation part, choose **Assign Imported Footprint**, and enter the simulator-to-pad mapping. Imported footprint files are stored locally and remain available if the original library moves.
- Save changeover switches, the DPDT relay, and the ideal DC supply in a native workspace for reuse. Browser circuit export requires models the browser supports.

### Added library parts and tools

- The displays in **Optoelectronics** include 16×2 and 16×4 character LCDs, both seven-segment polarities, a 64×64 HUB75E P1.5 RGB panel, and a 32×16 HUB12 P10 monochrome panel. **Switches** includes a 4×4 keypad. Click its keys, use the context menu, or set `keys` in Properties to close multiple contacts.
- **Sensors**, **Interface**, **Logic**, **Storage**, **Audio**, and **Transistors** include DS1307, PCF8574T, LM35, MAX485 and its module, CD4094, microSD, MAX98357A, a reference I²S microphone and powered speaker, speaker, active buzzer, BC548 and BC557. The earlier DS3231, HX711, motor, power, and relay models remain available. Resistor presets are 220 Ω, 470 Ω, and 1 kΩ.
- **Tools → Oscilloscope** places a two-input instrument. Wire **CH1** and **CH2** to the nets you want to measure and press **Run**. The window opens with voltage and logic views, time and voltage scales, hold, frequency and edge readouts, and CSV export. Voltages are ground-referenced and use the circuit solver. Controller signals are sampled, so pulses shorter than the sampling interval can be missed.
- **Tools → Signal Generator** places an ideal square, sine, triangle, or sawtooth source. Set its frequency, peak-to-peak voltage, offset, and square-wave duty cycle in **Properties**. **Pattern Generator** repeats up to 256 hexadecimal bytes through eight outputs, with D0 carrying the least significant bit. Set the byte step rate and logic-high voltage in **Properties**.
- **Tools → 1 kHz Oscilloscope Lab** opens a boardless example. Press **Run** and compare the 0–5 V generator on CH1 with the 0–2.5 V equal-resistor divider on CH2. Change the resistor ratio or generator settings and run again to compare the measured trace. Boardless simulation uses the existing bounded circuit solver.
- A circuit without a controller can also run directly. For an LED test, wire a DC supply, a series resistor, an LED, and a switch into a complete loop, then press **Run** and operate the switch.
- **Tools → DC Wattmeter** measures signed instantaneous power. Wire V_POS and V_NEG across the load and I_POS and I_NEG in series with it. The current input models a 0.1 Ω shunt. **I²C / SPI Monitor** shows transactions made by the modeled AVR interfaces. **DC Voltmeter**, **DC Ammeter**, and **Serial Monitor** place the corresponding wired instruments.
- **Editor** opens the internal Arduino Code Editor, Arduino IDE, or VS Code with PlatformIO. An external editor opens a new local copy, with source and a matching board configuration where supported. Select the executable when discovery cannot find it. Edits to the copy stay there. The VS Code path requires the PlatformIO extension.
- **Tools → PCB Design** provides footprint mappings for terminal blocks with 2–10 pins, Relimate-style connectors with 2–20 pins, a test pin, and distinct Ø40 mm and Ø4 mm non-plated mounting holes. Display, panel and breakout reference profiles identify connector footprints or a specific package. Compare the selected profile with the physical module before fabrication.

## Compiler

Tools → Compiler settings accepts installed Node/Arduino CLI/YAML paths. Blank paths use environment/PATH discovery and recognize an existing local SimuLab toolchain installation. The compiler implementation is bundled independently here; it never imports sibling source at runtime.

```powershell
$env:ARDUINO_CLI = 'C:\tools\arduino-cli.exe'
$env:ARDUINO_CONFIG = 'C:\tools\arduino-cli.yaml'
.\Run-Desktop.ps1
```

The app owns a private loopback compiler companion on an OS-assigned port and keeps its token in memory. Each host has a private sketch workspace and artifact cache that are cleared when it closes. For supported ESP32 profiles on Arduino CLI 1.5, SimuLab retains a validated core archive across launches. Sketch edits still compile and link against the selected board. A missing or invalidated archive requires a core build. ESP32 compiler jobs are sized for the available CPU and memory. Toolchain startup never downloads cores. Library installation is a separate explicit Tools action. Physical upload is not exposed by this release.

## Reuse and plugins

Qt-free domain modules accept an injected registry and portable dictionaries; transports accept explicit paths/cache/services. A trusted local Python plugin exports `register(registry)`. See [working example](plugins/green_indicator.py), [plugin guide](plugins/README.md), [architecture](docs/ARCHITECTURE.md), [browser migration](docs/BROWSER_MIGRATION.md), [tests](docs/TESTING.md), and [progress ledger](progress.md).

An `engineKind` alias reuses a parameterized electrical model and native renderer. Missing models/pin mappings fail visibly. Custom native kinds need the same plugin when reopened; the browser's closed catalogue cannot import them directly. Public APIs have Doxygen-compatible docstrings; run `doxygen Doxyfile` when installed.

## Verification and limits

Automated checks cover native editing/persistence/plugins/ownership, real Uno/Nano/Mega execution, official S3 boot/GPIO/input, wired UART/debugger, and compiler cancellation/cleanup. A separate native smoke compiles new Uno source and observes its UART/register state, then controls S3 GPIO through MicroPython. No physical-board parity is claimed.

The simulator uses bounded linear DC and behavioral devices. BC548/BC557 model saturated contacts. The audio models report voltage, frequency or decoded PCM and the I²S microphone generates a configurable tone. Host sound playback and microphone capture are outside these models. The microSD card starts with a FAT16 volume and supports single-block transfers over mode-0 SPI. Files survive an MCU reset within the loaded session. Loading a new session reinitializes the card. AVR supports wired single-ended ADC and the desktop hardware SPI routes for microSD and HUB12. AVR EEPROM, source-level debugging, Mega UART instances other than UART0, and S3 external I²C/SPI/I²S/RMT remain outside the verified paths. Build manual firmware for the selected controller because Intel HEX carries no universal MCU identity. Flash/PSRAM limits depend on the emulator.

Measured engine throughput was1.58× the browser worker for one equivalent short Uno workload, not a universal speed guarantee. Stable native projections avoid redundant repainting; large changing scenes remain more expensive. Reproduce measurements using the benchmark scripts.

```powershell
.\Setup.ps1 -Development
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\verify_native.py
.\.venv\Scripts\python.exe scripts\benchmark_native.py
node scripts\benchmark_engine.mjs --browser --samples 3 --duration-ms 1000
.\Build-Desktop.ps1
```

The native smoke needs an installed compiler, uses an offscreen window and never uploads to a board. Normal runtime tests need no compiler. Asset source commits, SHA-256 and license notices are bundled. `scripts/import_browser.mjs` refreshes source snapshots during development only; installed apps run without sibling repositories.

The optional `--browser` benchmark requires the browser frontend checkout with Vite/Playwright installed; select another checkout with `--frontend PATH`. Omit `--browser` for a standalone native engine benchmark.
