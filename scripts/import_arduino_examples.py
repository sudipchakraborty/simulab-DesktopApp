"""@brief Build portable learning projects from the installed Arduino IDE Examples tree."""

from __future__ import annotations

import argparse
from collections import Counter
from functools import cache
import json
from math import atan2, degrees
import os
from pathlib import Path

from simulab_desktop.core.documents import load_document, new_workspace, serialize_document
from simulab_desktop.core.local_files import write_atomic_bytes
from simulab_desktop.core.ports import NET_LABEL_KIND, PORT_PIN
from simulab_desktop.core.registry import RESOURCES, create_registry
from simulab_desktop.core.sml_format import encode_sml
from simulab_desktop.examples import load_example
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts, save_pcb_project


REPO = Path(__file__).resolve().parents[1]
PROFILE_FILES = ("arduino_basic_examples.json", "arduino_advanced_examples.json")
CODE_SUFFIXES = {".ino", ".h", ".hpp", ".c", ".cpp"}
LOCAL_LIBRARIES = {"p05_ServoMoodIndicator": "Servo", "p11_CrystalBall": "LiquidCrystal",
                   "p12_KnockLock": "Servo", "p13_TouchSensorLamp": "CapacitiveSensor"}
LESSON_HARNESSES = {"adxl335-breakout", "memsic-2125", "ping-ultrasonic", "dc-supply", "piezo-pickup", "servo",
                    "dc-motor", "h-bridge", "lcd1602", "speaker"}
LAB_PIN_LABELS = {"uno", "mega2560", "serial-monitor", "potentiometer", "tmp36", "opto-4n35",
                  "adxl335-breakout", "memsic-2125", "ping-ultrasonic"}
LESSON_PACKAGES = {
    "panasonic-eeufr1e101": (
        FootprintBinding("Capacitor_THT:CP_Radial_D6.3mm_P2.50mm", {"1": ("1",), "2": ("2",)}),
        "Panasonic EEU-FR1E101 bypass capacitor dimensions",
        "https://industrial.panasonic.com/ww/products/pt/aluminum-cap-lead/models/EEUFR1E101",
    ),
}
DATASHEETS = {
    "uno": ("Arduino UNO R3 pinout", "https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf"),
    "mega2560": ("Arduino Mega 2560 Rev3 pinout", "https://docs.arduino.cc/resources/pinouts/A000067-full-pinout.pdf"),
    "potentiometer": ("Bourns 3386 trimmer", "https://www.bourns.com/docs/product-datasheets/3386.pdf"),
    "tmp36": ("Analog Devices TMP36", "https://www.analog.com/media/en/technical-documentation/data-sheets/TMP35_36_37.pdf"),
    "adxl335-breakout": ("Adafruit regulated ADXL335 wiring", "https://learn.adafruit.com/adafruit-analog-accelerometer-breakouts/arduino-wiring"),
    "memsic-2125": ("Parallax 28017 documentation", "https://www.parallax.com/package/memsic-2125-dual-axis-accelerometer-downloads/"),
    "ping-ultrasonic": ("Parallax PING))) documentation", "https://www.parallax.com/product/ping-ultrasonic-distance-sensor/"),
    "opto-4n35": ("Vishay 4N35 optocoupler datasheet", "https://www.vishay.com/docs/81181/4n35.pdf"),
    "irf520": ("Vishay IRF520 MOSFET datasheet", "https://www.vishay.com/docs/91017/irf520.pdf"),
    "diode-1n4007": ("Vishay 1N4007 rectifier datasheet", "https://www.vishay.com/docs/88503/1n4001.pdf"),
    "led-matrix-8x8": ("Lumex LDM-24488NI datasheet", "https://www.lumex.com/datasheet/files/LDM-24488NI.pdf"),
}


def write_json(path: Path, payload: dict) -> None:
    """@brief Save a readable, UTF-8 project manifest."""
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@cache
def schematic_application():
    """@brief Keep one Qt application alive for terminal layout and schematic printing."""
    if os.name != "nt" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class Circuit:
    """@brief Translate small wiring recipes into checked SimuLab components and explicit nets."""

    def __init__(self, registry, board):
        self.registry = registry
        self.workspace = new_workspace(registry)
        self.project = self.workspace["circuit"]
        self.parts = {}
        self.wires = set()
        self.slot = 0
        self.rows = 1
        self.columns = 1
        self.indices = Counter()
        if board:
            self.workspace["board"] = board
            self.add("controller", board, (115, 167))

    def position(self):
        """@return The next reusable lane for an input, output, or device group."""
        col, row = divmod(self.slot, 5)
        self.slot += 1
        self.rows = max(self.rows, row + 1)
        self.columns = max(self.columns, col + 1)
        return 440 + 480 * col, 145 + 150 * row

    def add(self, identity, kind, position, properties=None):
        """@brief Place a real registered device and assign a stable reference."""
        part = self.registry.create(kind, *position)
        definition = self.registry.get(kind)
        prefix = (definition.get("kicadReference") or {
            "resistor": "R", "led": "D", "switch": "SW", "servo": "J",
        }.get(definition.get("engineKind", kind)) or "U")
        self.indices[prefix] += 1
        part["id"] = identity
        part["properties"]["designator"] = f"{prefix}{self.indices[prefix]}"
        if kind in LAB_PIN_LABELS:
            part["properties"]["showPinLabels"] = True
        part["properties"].update(properties or {})
        self.parts[identity] = part
        self.project["components"].append(part)

    def _endpoint(self, reference):
        identity, pin = ("controller", reference[1:]) if reference.startswith("@") else reference.split(".", 1)
        kind = self.parts[identity]["kind"]
        if pin not in {item["id"] for item in self.registry.pins(kind)}:
            raise ValueError(f"{reference} is not a terminal on {kind}.")
        return {"componentId": identity, "pinId": pin}

    def net(self, *references):
        """@brief Connect all named terminals with explicit wires and no implicit crossings."""
        anchor, *destinations = references
        first = self._endpoint(anchor)
        for reference in destinations:
            edge = frozenset((anchor, reference))
            if len(edge) != 2 or edge in self.wires:
                continue
            self.wires.add(edge)
            color = "#703757" if anchor == "@GND" else "#a23e34" if anchor == "@5V" else "#247045"
            self.project["wires"].append({"id": f"wire-{len(self.wires)}", "from": first,
                                          "to": self._endpoint(reference), "label": "", "color": color})

    def led(self, pin, color):
        x, y = self.position()
        resistor, led = f"series-{pin}", f"led-{pin}"
        self.add(resistor, "resistor-220", (x, y))
        self.add(led, f"led-{color}", (x + 215, y))
        self.net(f"@{pin}", f"{resistor}.1")
        self.net(f"{resistor}.2", f"{led}.A")
        self.net("@GND", f"{led}.K")

    def button(self, pin, mode):
        x, y = self.position()
        switch, resistor = f"button-{pin}", f"bias-{pin}"
        self.add(switch, "switch-push-to-on", (x, y))
        self.net(f"@{pin}", f"{switch}.1")
        self.net("@5V" if mode == "down" else "@GND", f"{switch}.2")
        if mode != "internal":
            self.add(resistor, "resistor", (x + 180, y + 40), {"resistanceOhms": 10000})
            self.net(f"@{pin}", f"{resistor}.1")
            self.net("@GND" if mode == "down" else "@5V", f"{resistor}.2")

    def analog(self, pin, sensor):
        x, y = self.position()
        identity = f"sensor-{pin}"
        if sensor == "pot":
            self.add(identity, "potentiometer", (x, y))
            self.net("@GND", f"{identity}.1")
            self.net(f"@{pin}", f"{identity}.2")
            self.net("@5V", f"{identity}.3")
        elif sensor == "light":
            self.add(identity, "ldr", (x, y))
            load = f"divider-{pin}"
            self.add(load, "resistor", (x + 185, y), {"resistanceOhms": 10000})
            self.net("@5V", f"{identity}.1")
            self.net(f"@{pin}", f"{identity}.2", f"{load}.1")
            self.net("@GND", f"{load}.2")
        elif sensor == "temperature":
            self.add(identity, "tmp36", (x, y))
            bypass = f"bypass-{pin}"
            self.add(bypass, "capacitor-104", (x + 195, y))
            self.net("@5V", f"{identity}.VCC", f"{bypass}.1")
            self.net("@GND", f"{identity}.GND", f"{bypass}.2")
            self.net(f"@{pin}", f"{identity}.OUT")
        else:
            raise ValueError(f"Unknown analog input recipe: {sensor}.")

    def tone(self, pin):
        x, y = self.position()
        resistor, speaker = f"tone-series-{pin}", f"tone-speaker-{pin}"
        self.add(resistor, "resistor-220", (x, y))
        self.add(speaker, "speaker", (x + 210, y))
        self.net(f"@{pin}", f"{resistor}.1")
        self.net(f"{resistor}.2", f"{speaker}.POS")
        self.net("@GND", f"{speaker}.NEG")

    def named_nets(self, nets):
        """@brief Place editable local labels using the actual canvas terminal coordinates.
        @param nets Map displayed net names to their physical terminal references.
        """
        from PySide6.QtGui import QTransform
        from simulab_desktop.ui.canvas import CircuitScene
        from simulab_desktop.ui.port_symbols import port_layout

        schematic_application()
        scene = CircuitScene(self.registry)
        scene.set_project(self.project)
        width, height, pin_x, pin_y = port_layout(NET_LABEL_KIND)
        for name, references in nets.items():
            for index, reference in enumerate(references, 1):
                endpoint = self._endpoint(reference)
                item = scene.parts[endpoint["componentId"]]
                _, outer, inward = item.editable_pin_lead(endpoint["pinId"])
                start = item.mapToScene(outer)
                outward = item.mapToScene(outer - inward) - start
                rotation = (round(degrees(atan2(outward.y(), outward.x())) / 90) * 90) % 360
                label_pin = (QTransform().translate(width / 2, height / 2).rotate(rotation)
                             .translate(-width / 2, -height / 2).map(pin_x, pin_y))
                port = self.registry.create(NET_LABEL_KIND, start.x() + 12 * outward.x() - label_pin[0],
                                            start.y() + 12 * outward.y() - label_pin[1])
                port.update(id=f"label-{name}-{index}", rotation=rotation)
                # Align the unrotated caption with its lead instead of the next terminal down.
                caption_x, caption_y = ((32 * outward.x(), -28) if rotation in (0, 180)
                                        else (24, 24 * outward.y()))
                port["properties"].update(netName=name, portSymbolScale=75, portTextScale=85, portStrokeScale=100,
                                          showReference=False, valueOffsetX=caption_x, valueOffsetY=caption_y)
                self.parts[port["id"]] = port
                self.project["components"].append(port)
                self.net(reference, f"{port['id']}.{PORT_PIN}")

    def populate(self, profile):
        """@brief Lay out each declared device, then validate all additional named connections."""
        for key, place in (("leds", self.led), ("buttons", self.button), ("analog", self.analog)):
            for pin, value in profile.get(key, ()):
                place(pin, value)
        for pin in profile.get("tone", ()):
            self.tone(pin)
        for identity, part in profile.get("parts", {}).items():
            self.add(identity, part["kind"], self.position(), part.get("properties"))
        for net in profile.get("nets", ()):
            self.net(*net)
        if profile.get("serial"):
            self.add("serial", "serial-monitor", self.position())
            self.net("@D0", "serial.TX")
            self.net("@D1", "serial.RX")
            self.net("@GND", "serial.GND")
        layout = profile.get("layout", {})
        for identity, (x, y) in layout.get("positions", {}).items():
            self.parts[identity]["position"] = {"x": x, "y": y}
        if named_nets := layout.get("namedNets"):
            self.named_nets(named_nets)


def circuit_workspace(registry, title, profile):
    """@brief Build the example circuit without substituting another MCU for unsupported boards."""
    board = profile.get("board", "uno")
    if title == "Blink":
        # Keep the exact circuit IDs and pin bindings used by the accompanying verified board.
        workspace = load_document(RESOURCES / "examples" / "uno-blink.json", registry)
        for part in workspace["circuit"]["components"]:
            if part["kind"] == "uno":
                part["properties"]["showPinLabels"] = True
        width, height = 1200, 800
    else:
        circuit = Circuit(registry, board)
        circuit.populate(profile)
        workspace = circuit.workspace
        default_size = (max(1200, 465 + 480 * circuit.columns), max(800, 230 + 150 * circuit.rows))
        width, height = profile.get("layout", {}).get("pageSize", default_size)
    project = workspace["circuit"]
    project["name"] = title
    project["sheets"] = [{"id": "sheet-1", "name": title, "width": width, "height": height}]
    annotation = [{"id": "lesson-title", "kind": "text", "points": [[80, 75]], "text": title,
                   "style": {"strokeColor": "#213a54", "fontSize": 34}}]
    if profile.get("availability") == "hardware-required":
        annotation.append({"id": "lesson-hardware", "kind": "text", "points": [[80, 118]],
                           "text": "Hardware required. See the project notes for the original setup.",
                           "style": {"strokeColor": "#913d26", "fontSize": 16}})
    project.setdefault("drawings", []).extend(annotation)
    return workspace


def copy_code(sketch, folder, dependencies=()):
    """@brief Keep original sketch names on disk and the native IDE main tab as sketch.ino."""
    code = {}
    files = []
    for source in sorted(p for p in sketch.parent.iterdir() if p.is_file() and p.suffix.lower() in CODE_SUFFIXES):
        name = "sketch.ino" if source == sketch else source.name
        destination = f"code/{source.name}"
        raw = source.read_bytes()
        (folder / destination).write_bytes(raw)
        if source == sketch and dependencies:
            # The AVR compiler finds a sketch-local header with quoted include syntax.
            # Keep the original Arduino file alongside the working IDE copy.
            library = LOCAL_LIBRARIES[sketch.stem].encode("ascii")
            translated = raw.replace(b"#include <" + library + b".h>", b'#include "' + library + b'.h"')
            if raw == translated:
                raise ValueError(f"Expected {library.decode()} include in {sketch.stem}.")
            destination = "code/simulab/sketch.ino"
            (folder / destination).parent.mkdir(exist_ok=True)
            (folder / destination).write_bytes(translated)
        code[name] = destination
        files.append({"name": name, "content": (folder / destination).read_text(encoding="utf-8-sig")})
    for source in dependencies:
        destination = f"code/{source.name}"
        if source.name in code:
            raise ValueError(f"Duplicate source name in {sketch.stem}: {source.name}.")
        (folder / destination).write_bytes(source.read_bytes())
        code[source.name] = destination
        files.append({"name": source.name, "content": source.read_text(encoding="utf-8-sig")})
    return code, files


def write_notes(folder, sketch, profile, project, pcb_message, *, local_library=False):
    """@brief Describe the demonstration, run requirements, and validated PCB route for the lesson."""
    status = "Hardware required" if profile.get("availability") == "hardware-required" else "SimuLab simulation"
    category = sketch.parents[2].name if sketch.parents[2].name.startswith("09.") else sketch.parents[1].name
    lines = [f"# {sketch.stem}", "", f"Arduino IDE examples · {category} · {status}", "", profile["notes"], ""]
    if status == "SimuLab simulation":
        lines.extend(("Open this lesson under **File → Example**. Press **Run Code** to run the supplied sketch. SimuLab uses the bundled build when its code and board match.", ""))
    if profile.get("serial"):
        lines.extend((f"Serial Monitor uses **{profile['serial']} baud** for this sketch.", ""))
    lines.extend(("## Project files", "", "- `code/` contains the Arduino sketch and applicable source companions.",
                  "- `schematics/` contains the SimuLab workspace and any prepared PCB files.",
                  "- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.", "", "## PCB", "", pcb_message, "",
                  "## References", "", "- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)",
                  "- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)"))
    for kind in dict.fromkeys(part["kind"] for part in project["components"]):
        if kind in DATASHEETS:
            name, link = DATASHEETS[kind]
            lines.append(f"- [{name}]({link})")
    for package in dict.fromkeys(part["package"] for part in profile.get("parts", {}).values() if "package" in part):
        _binding, name, link = LESSON_PACKAGES[package]
        lines.append(f"- [{name}]({link})")
    lines.extend(("", "The original source headers and attribution are preserved in the code folder.", ""))
    if local_library:
        lines.extend(("The IDE opens `code/simulab/sketch.ino`, which uses a quoted include to load the project-local library. "
                      "The original Arduino sketch is alongside it under `code/`. Library notices are in this folder.", ""))
    (folder / "documents/README.md").write_text("\n".join(lines), encoding="utf-8")


def retain_firmware(folder: Path, workspace: dict, manifest: dict) -> None:
    """@brief Retain an earlier build only if its source and target still match after refresh."""
    if manifest["availability"] != "simulation" or not (folder / "example.json").is_file():
        return
    try:
        previous = load_example(folder)
        image = previous.compiled_image(workspace)
    except (OSError, ValueError):
        return
    if image is not None:
        firmware = previous.firmware
        manifest["firmware"] = {"path": firmware.path.relative_to(folder.resolve()).as_posix(),
                                "board": firmware.board, "sourceSha256": firmware.source_digest}


def prepare_pcb(registry, folder, title, project, profile):
    """@brief Offer a PCB starter only when all modeled board parts can be mapped."""
    relative = f"schematics/{title}.simulab-pcb.json"
    if (folder / relative).is_file() and (folder / f"schematics/{title}.kicad_pcb").is_file():
        return relative, "A routed KiCad board and reference fabrication outputs are included. See the PCB verification notes in this folder."
    if profile.get("availability") == "hardware-required" or not any(
        part["kind"] not in ("uno", "mega2560", "serial-monitor") for part in project["components"]
    ):
        return None, "A custom carrier is optional for this lesson. Follow the original hardware requirements before planning a prototype."
    harnesses = {row["id"]: row["catalog_binding"] for row in pcb_parts(project, registry)
                 if row["kind"] in LESSON_HARNESSES and row["catalog_binding"] is not None}
    bindings = dict(harnesses)
    for identity, part in profile.get("parts", {}).items():
        if package := part.get("package"):
            bindings[identity] = LESSON_PACKAGES[package][0]
    outline = PcbProject(title, width=110, height=85, bindings=bindings)
    try:
        build_board_plan(project, registry, outline)
    except ValueError as error:
        return None, "Select and verify packages in PCB Design before generating this board. " + str(error)
    save_pcb_project(folder / relative, outline)
    note = ("The parts have catalog pin mappings and a PCB starter. Use **Tools → Create PCB from Simulation** to generate "
            "the carrier. In PCB Design, review placement, run DRC, and use **Fabrication → Gerber + Drill**.")
    if harnesses:
        note += " The assigned connectors use the terminal labels and pin map in PCB Design."
    return relative, note


def export_pdfs(registry, projects):
    """@brief Produce one vector schematic PDF per lesson with the normal print renderer."""
    # Native Windows Qt resolves the installed font files. Its offscreen plugin may draw boxes.
    from PySide6.QtGui import QFont, QFontMetricsF
    from simulab_desktop.ui.canvas import CircuitScene
    from simulab_desktop.ui.schematic_export import export_schematic

    app = schematic_application()
    metrics = QFontMetricsF(QFont("Segoe UI", 14))
    if metrics.boundingRect("Arduino").width() > 1000 or metrics.height() > 180:
        raise RuntimeError("Qt could not resolve a usable font for the schematic PDFs.")
    scene = CircuitScene(registry)
    for folder, project in projects:
        scene.set_project(project)
        export_schematic(scene, folder / "documents/Schematic.pdf", "pdf")
    app.processEvents()


def main():
    """@brief Import the official examples from a local Arduino IDE installation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Installed Arduino IDE resources/Examples directory")
    parser.add_argument("--output", type=Path, default=REPO / "examples")
    parser.add_argument("--libraries", type=Path, help="Prepared flat Arduino library companions by sketch name")
    parser.add_argument("--project", action="append", help="Refresh only the named original sketch(s)")
    pdf_mode = parser.add_mutually_exclusive_group()
    pdf_mode.add_argument("--skip-pdf", action="store_true", help="Retain existing PDFs instead of rerendering them")
    pdf_mode.add_argument("--pdf-only", action="store_true", help="Print the existing workspaces without replacing project assets")
    args = parser.parse_args()
    profiles = {}
    for file in PROFILE_FILES:
        profiles.update(json.loads(Path(__file__).with_name(file).read_text(encoding="utf-8")))
    sketches = sorted(path for path in args.source.rglob("*.ino") if path.parent.name == path.stem)
    actual = Counter(path.stem for path in sketches)
    if actual != Counter(profiles.keys()):
        raise ValueError(f"The installed sketch list differs from the audited profiles. Missing or repeated: {Counter(profiles.keys()) - actual}; new or repeated: {actual - Counter(profiles.keys())}.")
    if args.project:
        unknown = set(args.project) - actual.keys()
        if unknown:
            raise ValueError(f"Unknown Arduino sketch names: {', '.join(sorted(unknown))}.")
        sketches = [path for path in sketches if path.stem in args.project]

    registry = create_registry()
    if args.pdf_only:
        folders = [args.output / sketch.stem for sketch in sketches]
        export_pdfs(registry, ((folder, load_document(folder / "schematics/Simulation.sml", registry)["circuit"])
                               for folder in folders))
        print(f"Printed {len(folders)} schematic PDFs.")
        return
    projects = []
    counts = Counter()
    for sketch in sketches:
        title = sketch.stem
        folder = args.output / title
        for name in ("code", "schematics", "documents"):
            (folder / name).mkdir(parents=True, exist_ok=True)
        profile = dict(profiles[title])
        library_folder = args.libraries / title if args.libraries else None
        dependencies = sorted(p for p in library_folder.iterdir() if p.suffix.lower() in CODE_SUFFIXES) if library_folder and library_folder.is_dir() else ()
        if library_folder and library_folder.is_dir():
            for notice in library_folder.glob("*.txt"):
                (folder / "documents" / notice.name).write_bytes(notice.read_bytes())
        required = LOCAL_LIBRARIES.get(title)
        if required and not dependencies:
            profile["availability"] = "hardware-required"
            profile["notes"] += f" Building this original sketch requires the {required} Arduino library."

        code, files = copy_code(sketch, folder, dependencies)
        workspace = circuit_workspace(registry, title, profile)
        workspace["files"] = files
        project = workspace["circuit"]
        pcb, pcb_message = prepare_pcb(registry, folder, title, project, profile)
        manifest = {"schemaVersion": 1, "id": f"arduino-{title.lower().replace('_', '-')}", "title": title,
                    "category": sketch.relative_to(args.source).parts[0], "workspace": "schematics/Simulation.sml",
                    "code": code, "availability": profile.get("availability", "simulation"), "notes": profile["notes"]}
        if pcb is not None:
            manifest["pcb"] = pcb
        retain_firmware(folder, workspace, manifest)
        data = serialize_document(workspace, registry).encode("utf-8")
        write_atomic_bytes(folder / manifest["workspace"], encode_sml(data))
        write_json(folder / "example.json", manifest)
        write_notes(folder, sketch, profile, project, pcb_message, local_library=bool(dependencies))
        projects.append((folder, project))
        counts[manifest["availability"]] += 1
        counts["pcb-starters"] += pcb is not None
    if not args.skip_pdf:
        export_pdfs(registry, projects)
    print(f"Imported {len(projects)} Arduino IDE projects: {dict(counts)}")


if __name__ == "__main__":
    main()
