"""@brief Validate portable workspace data and persist native SML or imported JSON."""
from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import NamedTuple

from .registry import ComponentRegistry, RESOURCES
from .capacitors import CAPACITANCE_BOUNDS_NF, CAPACITANCE_PROPERTY, CAPACITOR_MODEL
from .local_files import file_write_lock, write_atomic_bytes
from .native_parts import DEFINITIONS as NATIVE_DEFINITIONS, validate_native_properties
from .no_connect import NO_CONNECT_PINS, supports_no_connect
from .bench import GENERATOR_KINDS, validate_generator
from .physics_parameters import LED_DEFAULTS, validate_led_parameters
from .ports import (MAX_PORT_NAME_LENGTH, NET_FLAG_KINDS, NET_FLAG_MAX_WIDTH, NET_FLAG_MIN_WIDTH, NET_FLAG_WIDTH,
                    PORT_DEFAULT_NETS, PORT_KINDS, PORT_SCALE_MAX, PORT_SCALE_MIN, PORT_SCALE_PROPERTIES)
from .schematic_drawings import normalize_schematic_drawings
from .schematic_geometry import (DEFAULT_WIRE_COLOR, LEAD_LENGTH_MAX, LEAD_LENGTH_MIN, SCHEMATIC_DISPLAY_PROPERTIES,
                                 WIRE_COLOR_OVERRIDE, validate_schematic_display, validate_wire_color,
                                 validate_wire_routing, validate_wire_width)
from .schematic_images import MAX_SCHEMATIC_IMAGES, MAX_SCHEMATIC_IMAGE_SIZE, MIN_SCHEMATIC_IMAGE_SIZE, validate_image_asset
from .sml_format import MAX_SML_FILE_BYTES, MAX_SML_WORKSPACE_BYTES, SML_EXTENSION, decode_sml, encode_sml
from .sheets import (CUSTOM_PAPER_SIZE, MAX_SHEETS, MAX_SHEET_NAME_LENGTH, MAX_SHEET_SIZE,
                     MIN_SHEET_SIZE, PAPER_SIZES_MM, SHEET_ORIENTATIONS, TITLE_BLOCK_FIELDS,
                     component_sheet_id, project_sheets, sheet_border_inset_limit_mm)
from .simulation_exclusion import EXCLUDE_FROM_SIMULATION
from .variants import (DC_SUPPLY_BOUNDS, DPDT_COIL_RESISTANCE_MAX, MOMENTARY_SWITCH,
                       NATIVE_VARIANT_KINDS, SWITCH_VARIANTS)

SCHEMAS = ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0")
BOARDS = ("uno", "nano", "mega2560", "esp32", "esp32s3", "yd-n16r8")
_WORKSPACE_TEXT_LIMIT = 3_100_000
BLANK_SKETCH = "void setup() {\n}\n\nvoid loop() {\n}\n"
_BASE = {"uno", "led", "resistor", "switch", "junction"}
_DEVICES = {"ds3231", "mux4067", "dc-motor", "ws2812", "relay", "h-bridge"}
_EXPANDED = {"nano", "mega2560", "voltmeter", "ammeter", "hx711", "dht22",
             "stepper", "stepper-driver", "servo", "tactile-switch", "electromagnetic-switch",
             "arm-6dof", "universal-arm", "dobot-magician", "uarm-metal", "conveyor",
             "robotic-car", "ir-emitter", "ir-detector"}
_PARAMETER_BOUNDS = {
    "rangeV": (.001, 10000), "rangeA": (.000001, 10000),
    "shuntOhms": (.000001, 1000000), "rawValue": (-8388608, 8388607),
    "rawValueB": (-8388608, 8388607), "temperatureC": (-40, 80),
    "humidityPct": (0, 100), "stepsPerTurn": (1, 10000),
    "maxStepHz": (1, 100000), "minAngle": (-360, 360), "maxAngle": (-360, 360),
    "speedDegS": (.01, 2000), "ratedVoltage": (1, 48), "resistanceOhms": (1, 100000),
    "delayUs": (0, 1e6), "link1Mm": (1, 5000), "link2Mm": (1, 5000),
    "speedMps": (.001, 20), "trackM": (.01, 10), "xM": (-10000, 10000),
    "yM": (-10000, 10000), "rangeM": (.001, 10000),
}


def _object(value, field="object") -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"Invalid {field}: expected an object")
    return value


def _text(value, maximum=200, field="text") -> str:
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f"Invalid {field}: expected text of at most {maximum} characters")
    return value


def _identifier(value) -> str:
    value = _text(value, 100, "identifier")
    if not re.fullmatch(r"[\w.-]+", value, re.ASCII):
        raise ValueError("Invalid identifier")
    return value


def _number(value, minimum, maximum, field="number"):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"Invalid {field}: must be finite within {minimum}..{maximum}")
    return value


def _integer(value, field="integer") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 2**53 - 1:
        raise ValueError(f"Invalid {field}: expected a positive safe integer")
    return value


def _json(text: str, limit: int):
    if not isinstance(text, str) or len(text) > limit:
        raise ValueError(f"Document exceeds {limit} character limit")
    def bad_constant(value):
        raise ValueError(f"Nonfinite JSON number: {value}")
    try:
        return json.loads(text, parse_constant=bad_constant)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"Invalid JSON document: {error}") from error


def _endpoint(value) -> dict:
    value = _object(value, "endpoint")
    return {"componentId": _identifier(value.get("componentId")),
            "pinId": _identifier(value.get("pinId"))}


def _validate_properties(kind: str, properties: dict, registry: ComponentRegistry):
    if "leadLength" in properties:
        _number(properties["leadLength"], LEAD_LENGTH_MIN, LEAD_LENGTH_MAX, field="Lead length")
    if NET_FLAG_WIDTH in properties:
        width = properties[NET_FLAG_WIDTH]
        if kind not in NET_FLAG_KINDS:
            raise ValueError("Net flag width is reserved for net flags.")
        if type(width) is not int or not NET_FLAG_MIN_WIDTH <= width <= NET_FLAG_MAX_WIDTH:
            raise ValueError(f"Net flag width must be a whole number within {NET_FLAG_MIN_WIDTH}..{NET_FLAG_MAX_WIDTH}.")
    for name in properties.keys() & PORT_SCALE_PROPERTIES:
        if kind not in PORT_KINDS:
            raise ValueError("Port size settings are reserved for schematic ports.")
        scale = properties[name]
        if type(scale) is not int or not PORT_SCALE_MIN <= scale <= PORT_SCALE_MAX:
            raise ValueError(f"{name} must be a whole percentage within {PORT_SCALE_MIN}..{PORT_SCALE_MAX}.")
    if kind in PORT_KINDS:
        properties["netName"] = _text(properties.get("netName", PORT_DEFAULT_NETS.get(kind, "")),
                                      MAX_PORT_NAME_LENGTH, "port net name").strip()
        return
    definition = registry.get(kind)
    if kind in NATIVE_VARIANT_KINDS:
        for key, default in definition["defaultProperties"].items():
            if not kind.startswith("led-") or key not in LED_DEFAULTS:
                properties.setdefault(key, default)
        if kind == "dc-supply":
            _number(properties["voltage"], *DC_SUPPLY_BOUNDS, field="voltage")
        if kind in GENERATOR_KINDS:
            validate_generator(properties, kind)
        if kind in SWITCH_VARIANTS and not isinstance(properties["pressed"], bool):
            raise ValueError("pressed must be boolean")
        if kind == MOMENTARY_SWITCH:
            properties["pressed"] = False
        if kind.startswith("led-") and not (isinstance(properties["color"], str)
                                             and re.fullmatch(r"#[0-9a-fA-F]{6}", properties["color"])):
            raise ValueError("LED color must use #RRGGBB")
        if kind.startswith("resistor-"):
            _number(properties["resistanceOhms"], 1e-6, 1e12, "resistanceOhms")
        if kind == "relay-dpdt":
            _number(properties["resistanceOhms"], 1, DPDT_COIL_RESISTANCE_MAX, "resistanceOhms")
    effective_kind = definition.get("engineKind", kind)
    if effective_kind == CAPACITOR_MODEL:
        defaults = {**NATIVE_DEFINITIONS[CAPACITOR_MODEL]["defaultProperties"], **definition["defaultProperties"]}
        capacitance = properties.setdefault(CAPACITANCE_PROPERTY, defaults[CAPACITANCE_PROPERTY])
        _number(capacitance, *CAPACITANCE_BOUNDS_NF, field="Capacitance (nF)")
        voltage = properties.setdefault("ratedVoltage", defaults["ratedVoltage"])
        _number(voltage, .01, 100_000, field="Rated voltage (V)")
    if effective_kind == "led":
        validate_led_parameters(properties)
    if effective_kind in NATIVE_DEFINITIONS:
        validate_native_properties(effective_kind, properties)
    if effective_kind not in _EXPANDED - {"nano", "mega2560", "tactile-switch"}:
        return
    for key, value in properties.items():
        if key in _PARAMETER_BOUNDS:
            _number(value, *_PARAMETER_BOUNDS[key], field=key)
        if key == "rateHz" and (isinstance(value, bool) or value not in (10, 80)):
            raise ValueError("rateHz must be 10 or 80")
        if key in ("blocked", "pressed") and not isinstance(value, bool):
            raise ValueError(f"{key} must be boolean")
        if key == "channel" and (not isinstance(value, str) or not 1 <= len(value) <= 100):
            raise ValueError("channel must be 1..100 characters")
    if effective_kind == "servo" and properties.get("minAngle", -90) > properties.get("maxAngle", 90):
        raise ValueError("Minimum angle must not exceed maximum angle")


def _parse_sheets(value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SHEETS:
        raise ValueError(f"Expected 1..{MAX_SHEETS} sheets")
    sheets, ids = [], set()
    for raw in value:
        sheet = _object(raw, "sheet")
        identity = _identifier(sheet.get("id"))
        if identity in ids:
            raise ValueError("Duplicate sheet ID")
        ids.add(identity)
        name = _text(sheet.get("name"), MAX_SHEET_NAME_LENGTH, "sheet name").strip()
        if not name:
            raise ValueError("Sheet name must not be empty")
        parsed = {"id": identity, "name": name,
                  "width": _number(sheet.get("width"), MIN_SHEET_SIZE, MAX_SHEET_SIZE, "sheet width"),
                  "height": _number(sheet.get("height"), MIN_SHEET_SIZE, MAX_SHEET_SIZE, "sheet height")}
        for key, choices, label in (
            ("paperSize", (CUSTOM_PAPER_SIZE, *PAPER_SIZES_MM), "sheet paper size"),
            ("orientation", SHEET_ORIENTATIONS, "sheet orientation"),
        ):
            if key in sheet:
                if sheet[key] not in choices:
                    raise ValueError(f"Invalid {label}")
                parsed[key] = sheet[key]
        for key, label in (("showTitleBlock", "title block visibility"), ("showBorder", "border visibility")):
            if key in sheet:
                if not isinstance(sheet[key], bool):
                    raise ValueError(f"Invalid {label}")
                parsed[key] = sheet[key]
        if "borderInsetMm" in sheet:
            maximum = sheet_border_inset_limit_mm(parsed["width"], parsed["height"])
            parsed["borderInsetMm"] = _number(sheet["borderInsetMm"], 0, maximum, "border inset")
        if "titleBlock" in sheet:
            block = _object(sheet["titleBlock"], "title block")
            parsed["titleBlock"] = {
                key: _text(block[key], limit, f"title block {label.lower()}")
                for key, (label, limit) in TITLE_BLOCK_FIELDS.items() if key in block
            }
        sheets.append(parsed)
    return sheets


def _parse_images(value, sheet_ids: set[str]) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_SCHEMATIC_IMAGES:
        raise ValueError(f"Expected at most {MAX_SCHEMATIC_IMAGES} schematic images.")
    images, ids = [], set()
    for raw in value:
        image = _object(raw, "schematic image")
        identity = _identifier(image.get("id"))
        if identity in ids:
            raise ValueError("Duplicate schematic image ID.")
        ids.add(identity)
        position = _object(image.get("position"), "image position")
        parsed = {
            "id": identity,
            "asset": validate_image_asset(image.get("asset")),
            "position": {axis: _number(position.get(axis), -100_000, 100_000, "image coordinate") for axis in ("x", "y")},
            "width": _number(image.get("width"), MIN_SCHEMATIC_IMAGE_SIZE, MAX_SCHEMATIC_IMAGE_SIZE, "image width"),
            "height": _number(image.get("height"), MIN_SCHEMATIC_IMAGE_SIZE, MAX_SCHEMATIC_IMAGE_SIZE, "image height"),
        }
        if "sheetId" in image:
            sheet_id = _identifier(image["sheetId"])
            if sheet_id not in sheet_ids:
                raise ValueError(f"Schematic image '{identity}' refers to an unknown sheet.")
            parsed["sheetId"] = sheet_id
        images.append(parsed)
    return images


def parse_project(text: str, registry: ComponentRegistry) -> dict:
    """@brief Validate untrusted circuit JSON, preserving explicit endpoint topology.

    @param text CircuitProject schemas 1.0.0 through 1.4.0 and optional desktop sheet metadata.
    @param registry Allowed built-in and explicitly installed plugin kinds.
    @return Sanitized circuit dictionary with sheet placement, annotations and logical port assignments.
    """
    root = _object(_json(text, 2_000_000), "circuit")
    version = root.get("schemaVersion")
    if version not in SCHEMAS:
        raise ValueError("Unsupported circuit schema; expected 1.0.0 through 1.4.0")
    parts, wires = root.get("components"), root.get("wires")
    if not isinstance(parts, list) or len(parts) > 1000 or not isinstance(wires, list) or len(wires) > 5000:
        raise ValueError("Invalid component/wire arrays or limits exceeded")
    components = []
    result = {"schemaVersion": version, "name": _text(root.get("name")), "components": components, "wires": []}
    if "sheets" in root:
        result["sheets"] = _parse_sheets(root["sheets"])
    sheet_ids = {sheet["id"] for sheet in project_sheets(result)}
    if "images" in root:
        result["images"] = _parse_images(root["images"], sheet_ids)
    if "drawings" in root:
        result["drawings"] = normalize_schematic_drawings(root["drawings"], sheet_ids=sheet_ids)
    endpoints = set()
    no_connect = set()
    ids = set()
    placements = {}
    for raw in parts:
        c = _object(raw, "component")
        identity = _identifier(c.get("id"))
        if identity in ids:
            raise ValueError("Duplicate component ID")
        ids.add(identity)
        kind = _text(c.get("kind"), field="component kind")
        definition = registry.get(kind)
        effective_kind = definition.get("engineKind", kind)
        minimum = 4 if effective_kind in ("serial-monitor", "debugger") else 3 if effective_kind in _EXPANDED else 2 if effective_kind in _DEVICES else 1 if effective_kind == "yd-esp32-s3" else 0
        if SCHEMAS.index(version) < minimum:
            raise ValueError(f"Component {kind} requires circuit schema {SCHEMAS[minimum]}")
        position = _object(c.get("position"), "position")
        properties = _object(c.get("properties"), "properties")
        if len(properties.keys() - SCHEMATIC_DISPLAY_PROPERTIES - {EXCLUDE_FROM_SIMULATION}) > 50:
            raise ValueError("Too many component properties")
        if EXCLUDE_FROM_SIMULATION in properties and not isinstance(properties[EXCLUDE_FROM_SIMULATION], bool):
            raise ValueError("Exclude from simulation must be boolean.")
        props = {}
        for key, value in properties.items():
            if not isinstance(key, str) or len(key) > 100 or key in ("__proto__", "prototype", "constructor"):
                raise ValueError("Invalid property name")
            if isinstance(value, str):
                props[key] = _text(value, 1000, "property")
            elif isinstance(value, bool):
                props[key] = value
            else:
                props[key] = _number(value, -1e12, 1e12, "property")
        validate_schematic_display(props)
        _validate_properties(kind, props, registry)
        rotation = _number(c.get("rotation"), 0, 359, "rotation")
        if rotation % 1:
            raise ValueError("Rotation must be a whole number of degrees")
        component = {"id": identity, "kind": kind, "label": _text(c.get("label")),
                     "position": {"x": _number(position.get("x"), -100000, 100000, "coordinate"),
                                  "y": _number(position.get("y"), -100000, 100000, "coordinate")},
                     "rotation": int(rotation), "properties": props}
        if "sheetId" in c:
            sheet_id = _identifier(c["sheetId"])
            if sheet_id not in sheet_ids:
                raise ValueError(f"Component '{identity}' refers to unknown sheet '{sheet_id}'")
            component["sheetId"] = sheet_id
        if NO_CONNECT_PINS in c:
            markers = c[NO_CONNECT_PINS]
            available = {pin["id"] for pin in definition["pins"] if supports_no_connect(kind, pin)}
            if (not isinstance(markers, list) or len(markers) > len(available)
                    or any(not isinstance(pin, str) or pin not in available for pin in markers)
                    or len(set(markers)) != len(markers)):
                raise ValueError("No Connect markers must name unique physical component pins.")
            if markers:
                component[NO_CONNECT_PINS] = sorted(markers)
                no_connect.update((identity, pin) for pin in markers)
        components.append(component)
        placements[identity] = component_sheet_id(component, result)
        endpoints.update((identity, p["id"]) for p in definition["pins"])
    wire_ids, pairs = set(), set()
    for raw in wires:
        wire = _object(raw, "wire")
        identity = _identifier(wire.get("id"))
        if identity in wire_ids:
            raise ValueError("Duplicate wire ID")
        wire_ids.add(identity)
        start, end = _endpoint(wire.get("from")), _endpoint(wire.get("to"))
        a, b = (start["componentId"], start["pinId"]), (end["componentId"], end["pinId"])
        if version != "1.4.0" and any(e[1] in ("DEBUG", "CONSOLE") for e in (a, b)):
            raise ValueError("Virtual instrument endpoints require schema 1.4.0")
        if a not in endpoints or b not in endpoints:
            raise ValueError("Wire references an unknown pin")
        if a in no_connect or b in no_connect:
            raise ValueError("A wired pin cannot have a No Connect marker.")
        if placements[a[0]] != placements[b[0]]:
            raise ValueError("Use named ports to connect pins on different sheets")
        pair = tuple(sorted((a, b)))
        if a == b or pair in pairs:
            raise ValueError("Self wire or duplicate connection")
        pairs.add(pair)
        color = validate_wire_color(_text(wire.get("color"), 9))
        parsed_wire = {"id": identity, "from": start, "to": end, "color": color,
                       "label": _text(wire.get("label"))}
        if wire.get(WIRE_COLOR_OVERRIDE) is True and color.lower() == DEFAULT_WIRE_COLOR:
            parsed_wire[WIRE_COLOR_OVERRIDE] = True
        if "routing" in wire:
            parsed_wire["routing"] = validate_wire_routing(wire["routing"])
        if "routingBias" in wire:
            parsed_wire["routingBias"] = _number(wire["routingBias"], 0, 1, "wire bend bias")
        if "routingPoints" in wire:
            points = wire["routingPoints"]
            if not isinstance(points, list) or not 1 <= len(points) <= 256:
                raise ValueError("Wire routes must have between 1 and 256 intermediate points")
            parsed_wire["routingPoints"] = [
                {axis: _number(_object(point, "wire point").get(axis), -200000, 200000, "wire coordinate")
                 for axis in ("x", "y")}
                for point in points
            ]
        if "strokeWidth" in wire:
            parsed_wire["strokeWidth"] = validate_wire_width(wire["strokeWidth"])
        result["wires"].append(parsed_wire)
    return result


def new_workspace(registry: ComponentRegistry, board_kind: str | None = None) -> dict:
    """@brief Create a blank browser workspace, or explicitly place one controller with its starter.

    @param board_kind Optional catalogue controller kind; no reference firmware is selected implicitly.
    """
    project = {"schemaVersion": "1.4.0", "name": "Untitled circuit", "components": [], "wires": []}
    board, content = "uno", BLANK_SKETCH
    if board_kind is not None:
        effective_kind = registry.get(board_kind).get("engineKind", board_kind)
        if effective_kind not in ("uno", "nano", "mega2560", "yd-esp32-s3"):
            raise ValueError("Select a supported controller kind")
        project["components"].append(registry.create(board_kind, 80, 100))
        board = "esp32s3" if effective_kind == "yd-esp32-s3" else effective_kind
        starters_path = RESOURCES / "starters.json"
        if starters_path.is_file():
            starters = json.loads(starters_path.read_text(encoding="utf-8-sig"))
            starter = starters.get(effective_kind, {})
            content = starter.get("content", content)
    return {"version": "1.0.0", "circuit": project, "board": board,
            "files": [{"name": "sketch.ino", "content": content}],
            "activeFile": "sketch.ino", "activeTab": "hardware", "breakpoints": {}}


def _parse_document_source(text: str, registry: ComponentRegistry) -> tuple[dict, bool]:
    root = _object(_json(text, _WORKSPACE_TEXT_LIMIT), "workspace")
    if "schemaVersion" in root and "components" in root:
        workspace = new_workspace(registry)
        workspace["circuit"] = parse_project(text, registry)
        effective = [registry.get(c["kind"]).get("engineKind", c["kind"]) for c in workspace["circuit"]["components"]]
        boards = [kind for kind in effective if kind in ("uno", "nano", "mega2560", "yd-esp32-s3")]
        if len(boards) == 1:
            workspace["board"] = "esp32s3" if boards[0] == "yd-esp32-s3" else boards[0]
        return workspace, False
    if root.get("version") != "1.0.0" or root.get("board") not in BOARDS or root.get("activeTab") not in ("hardware", "code", "debugger", "serial"):
        raise ValueError("Invalid IDE workspace")
    raw_files = root.get("files")
    if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= 32:
        raise ValueError("Expected 1..32 source files")
    files, names, source_bytes = [], set(), 0
    for raw in raw_files:
        raw = _object(raw, "source file")
        name = _text(raw.get("name"), 70, "filename")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}\.(ino|h|hpp|cpp|c)", name) or re.match(r"^(con|prn|aux|nul|com\d|lpt\d)\.", name, re.I) or name.lower() in names:
            raise ValueError("Invalid or duplicate source filename")
        names.add(name.lower())
        content = _text(raw.get("content"), 1_000_000, "source content")
        try:
            source_bytes += len(content.encode("utf-8"))
        except UnicodeEncodeError as error:
            raise ValueError("Source contains invalid Unicode") from error
        f = {"name": name, "content": content}
        if "cursor" in raw:
            cursor = _object(raw["cursor"], "cursor")
            f["cursor"] = {"lineNumber": _integer(cursor.get("lineNumber"), "cursor line"),
                           "column": _integer(cursor.get("column"), "cursor column")}
        files.append(f)
    if source_bytes > 1_000_000 or "sketch.ino" not in names or root.get("activeFile") not in [f["name"] for f in files]:
        raise ValueError("Invalid source project: sketch.ino required, maximum 1 MB")
    breakpoints = _object(root.get("breakpoints"), "breakpoints")
    clean_breakpoints = {}
    for filename, lines in breakpoints.items():
        if filename not in [f["name"] for f in files] or not isinstance(lines, list) or len(lines) > 1000:
            raise ValueError("Invalid breakpoints")
        clean_breakpoints[filename] = [_integer(line, "breakpoint") for line in lines]
    return {"version": "1.0.0", "circuit": parse_project(json.dumps(root.get("circuit"), allow_nan=False), registry),
            "board": root["board"], "files": files, "activeFile": root["activeFile"],
            "activeTab": "hardware", "breakpoints": clean_breakpoints}, True


def parse_document(text: str, registry: ComponentRegistry) -> dict:
    """@brief Load a circuit or IDE document into sanitized workspace v1 with optional sheet data."""
    return _parse_document_source(text, registry)[0]


def serialize_document(workspace: dict, registry: ComponentRegistry, *, compact: bool = False) -> str:
    """@brief Serialize validated portable fields without private runtime credentials or artifacts.
    @param compact Use compact JSON within a native binary workspace.
    """
    try:
        clean = parse_document(json.dumps(workspace, ensure_ascii=True, allow_nan=False), registry)
        if compact:
            text = json.dumps(clean, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
            if len(text) > _WORKSPACE_TEXT_LIMIT:
                raise ValueError("Workspace document exceeds the supported size limit.")
            return text
        return json.dumps(clean, ensure_ascii=True, indent=2, allow_nan=False) + "\n"
    except (TypeError, RecursionError) as error:
        raise ValueError(f"Invalid portable document: {error}") from error


def save_document(path: str | Path, workspace: dict, registry: ComponentRegistry, *,
                  expected_revision: str | None = None, prepare_assets: Callable[[], None] | None = None,
                  image_assets: Callable[[], dict[str, bytes]] | None = None) -> str:
    """@brief Validate and atomically save a portable workspace.
    @param path Workspace destination.
    @param workspace Workspace data to validate and save.
    @param registry Component registry used to validate the workspace.
    @param expected_revision Require this on-disk digest before replacing an opened file.
    @param prepare_assets Optional publication of referenced assets after validating the destination.
    @param image_assets Optional provider for the exact PNGs referenced by a native SML workspace.
    @return Digest of the saved workspace bytes.
    """
    target = Path(path).expanduser().absolute()
    sml = target.suffix.casefold() == SML_EXTENSION
    data = serialize_document(workspace, registry, compact=sml).encode("utf-8")
    if expected_revision is None:
        target.parent.mkdir(parents=True, exist_ok=True)

    def check_revision():
        if document_revision(target) != expected_revision:
            raise ValueError("The workspace changed on disk. Use Save As to keep your edits.")

    check = check_revision if expected_revision is not None else None
    with file_write_lock(target, namespace="workspace",
                         conflict_message="The workspace is being saved by another editor. Try again."):
        if check is not None:
            check()
        if prepare_assets is not None:
            prepare_assets()
        if sml:
            assets = image_assets() if image_assets is not None else {}
            _check_image_assets(workspace, assets)
            data = encode_sml(data, assets)
        write_atomic_bytes(target, data, before_replace=check)
    return sha256(data).hexdigest()


def _read_document_bytes(path: str | Path) -> bytes:
    path = Path(path)
    limit = MAX_SML_FILE_BYTES if path.suffix.casefold() == SML_EXTENSION else MAX_SML_WORKSPACE_BYTES
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Workspace file exceeds the supported size limit.")
    return raw


def document_revision(path: str | Path) -> str | None:
    """@brief Read a bounded workspace revision for guarded saves.
    @param path Workspace source.
    @return Digest of the on-disk bytes, or None if the file is missing.
    """
    try:
        return sha256(_read_document_bytes(path)).hexdigest()
    except FileNotFoundError:
        return None


class WorkspaceSnapshot(NamedTuple):
    """@brief Validated data, exact file revision and native workspace format."""

    document: dict
    revision: str
    native: bool
    assets: dict[str, bytes] | None = None


def _check_image_assets(workspace: dict, assets: dict[str, bytes]) -> None:
    references = {image["asset"] for image in workspace.get("circuit", workspace).get("images", ())}
    if references != assets.keys():
        raise ValueError("The SML file's embedded images do not match its schematic.")


def load_document_snapshot(path: str | Path, registry: ComponentRegistry) -> WorkspaceSnapshot:
    """@brief Load a workspace and its exact on-disk revision together.
    @param path Workspace source.
    @param registry Component registry used to validate the workspace.
    @return Validated workspace, revision digest, envelope type, and SML image bytes if present.
    """
    path = Path(path)
    raw = _read_document_bytes(path)
    workspace, assets = decode_sml(raw) if path.suffix.casefold() == SML_EXTENSION else (raw, None)
    try:
        document, native = _parse_document_source(workspace.decode("utf-8-sig"), registry)
    except UnicodeError as error:
        raise ValueError("Document must use valid UTF-8") from error
    if assets is not None:
        if not native:
            raise ValueError("An SML file must contain a complete SimuLab workspace.")
        _check_image_assets(document, assets)
    return WorkspaceSnapshot(document, sha256(raw).hexdigest(), native, assets)


def load_document(path: str | Path, registry: ComponentRegistry) -> dict:
    """@brief Read a validated workspace, including explicitly imported legacy JSON."""
    return load_document_snapshot(path, registry).document
