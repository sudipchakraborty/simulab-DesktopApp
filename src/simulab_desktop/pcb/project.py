"""@brief PCB project settings and explicit conversion of simulation terminals to board pads."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from ..core.bench import BENCH_KINDS
from ..core.capacitors import CAPACITOR_MODEL
from ..core.component_captions import component_captions
from ..core.designators import valid_designator
from ..core.differential_pairs import differential_pair_board_names
from ..core.documents import parse_project
from ..core.local_files import file_write_lock
from ..core.netlist import build_nets, endpoint_key, validate_circuit
from ..core.ports import LOGICAL_CONNECTION_KINDS
from ..core.registry import ComponentRegistry
from ..core.variants import catalog_category
from ..footprints import load_footprint, validate_footprint
from ..footprints.catalog import catalog_footprint_for, footprint_catalog
from .power_entry import add_power_entries


_PROJECT_SUFFIX = ".simulab-pcb.json"
_NATIVE_FOOTPRINT_SUFFIX = ".simulab-footprint.json"
_PROJECT_LIMIT = 2_000_000
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_LIBRARY_FOOTPRINT = re.compile(r"[^\\/:]+:[^\\/:]+")
_VIRTUAL_INSTRUMENTS = {"serial-monitor", "debugger", "voltmeter", "ammeter"} | BENCH_KINDS
_REFERENCE_PREFIXES = {
    "led": "D", "rgb-led-common-cathode": "D", "ws2812": "D",
    "resistor": "R", "switch": "SW", "tactile-switch": "SW",
    "switch-spdt": "SW", "switch-dpdt": "SW", "electromagnetic-switch": "SW",
    "relay": "K", "relay-spdt": "K", "relay-dpdt": "K", "relay-spst-12v": "K",
    "dc-motor": "M", "stepper": "M", "dc-supply": "J",
    "resistor-220": "R", "resistor-470": "R", "resistor-1000": "R",
    "bc548": "Q", "bc557": "Q", "buzzer": "BZ", "test-pin": "TP",
    "fnd-common-anode": "DS", "fnd-common-cathode": "DS",
    "pcb-hole-40mm": "H", "pcb-hole-4mm": "H",
}


@dataclass(frozen=True)
class FootprintBinding:
    """@brief Choose one physical package and map named simulator pins to its pads.

    @param source KiCad library and footprint ID or a supported local footprint path.
    @param pins Simulator pin IDs mapped to one or more pad numbers on the package.
    @param excluded Omit this part intentionally when creating board connectivity.
    """

    source: str = ""
    pins: dict[str, tuple[str, ...]] = field(default_factory=dict)
    excluded: bool = False


@dataclass(frozen=True)
class PcbProject:
    """@brief Editable PCB project settings stored alongside the native KiCad board.

    @param name User-facing board project name.
    @param width Initial outline width in millimetres.
    @param height Initial outline height in millimetres.
    @param bindings Footprint choices keyed by the simulator's stable component IDs.
    """

    name: str
    width: float = 100
    height: float = 80
    bindings: dict[str, FootprintBinding] = field(default_factory=dict)


def _printable(value: str, maximum: int, *, empty: bool = False) -> bool:
    return isinstance(value, str) and len(value) <= maximum and (
        (empty and not value) or (value.isprintable() and bool(value.strip()))
    )


def footprint_binding_error(binding: FootprintBinding) -> str | None:
    """@brief Report structural problems before storing a footprint binding.
    @param binding Source and pin-to-pad choices to check.
    @return The first error, or None for a well-formed binding.
    """
    if not isinstance(binding, FootprintBinding) or type(binding.excluded) is not bool:
        return "Invalid footprint binding."
    if not _printable(binding.source, 1024, empty=True):
        return "Invalid footprint source."
    if not isinstance(binding.pins, dict) or len(binding.pins) > 200:
        return "Invalid pin mapping."
    for pin_id, pads in binding.pins.items():
        if not isinstance(pin_id, str) or not _IDENTIFIER.fullmatch(pin_id):
            return "Invalid simulator pin ID."
        if not isinstance(pads, tuple) or not 1 <= len(pads) <= 200:
            return f"Pin {pin_id} must map to one or more pad numbers."
        if any(not _printable(pad, 64) or pad != pad.strip() for pad in pads):
            return f"Pin {pin_id} has an invalid pad number."
        if len(set(pads)) != len(pads):
            return f"Pin {pin_id} repeats a pad number."
    return None


def _validate_settings(project: PcbProject) -> None:
    if not isinstance(project, PcbProject) or not _printable(project.name, 200):
        raise ValueError("Enter a PCB project name of up to 200 characters.")
    for label, value in (("width", project.width), ("height", project.height)):
        if type(value) not in (int, float) or not 1 <= value <= 2000:
            raise ValueError(f"PCB {label} must be 1–2000 mm.")
    if not isinstance(project.bindings, dict) or len(project.bindings) > 1000:
        raise ValueError("Invalid PCB footprint assignments.")
    for component_id, binding in project.bindings.items():
        if not isinstance(component_id, str) or not _IDENTIFIER.fullmatch(component_id):
            raise ValueError("Invalid component ID in the PCB project.")
        issue = footprint_binding_error(binding)
        if issue:
            raise ValueError(f"{component_id}: {issue}")


def board_path_for(path: str | Path) -> Path:
    """@brief Return the native board path for a SimuLab PCB settings file.

    @param path Path ending in .simulab-pcb.json.
    @return Adjacent file with the same base name and .kicad_pcb extension.
    """
    settings = Path(path)
    if not settings.name.lower().endswith(_PROJECT_SUFFIX) or len(settings.name) <= len(_PROJECT_SUFFIX):
        raise ValueError("PCB project files use the .simulab-pcb.json extension.")
    return settings.with_name(settings.name[:-len(_PROJECT_SUFFIX)] + ".kicad_pcb")


def save_pcb_project(path: str | Path, project: PcbProject) -> str:
    """@brief Validate and atomically persist a versioned PCB settings document.

    @param path Destination settings file.
    @param project Project settings and physical component binding choices.
    @return Revision digest of the exact written bytes.
    """
    _validate_settings(project)
    target = Path(path)
    raw = (json.dumps({"schemaVersion": 1, "project": asdict(project)}, ensure_ascii=False,
                      indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(raw) > _PROJECT_LIMIT:
        raise ValueError("PCB project exceeds the maximum settings file size.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, prefix=f".{target.name}.",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return sha256(raw).hexdigest()


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"PCB project repeats field '{key}'.")
        data[key] = value
    return data


def _load_binding(data: dict) -> FootprintBinding:
    if not isinstance(data, dict) or data.keys() != {"source", "pins", "excluded"} or not isinstance(data["pins"], dict):
        raise ValueError("Invalid footprint binding in the PCB project.")
    pins = {}
    for pin, pads in data["pins"].items():
        if not isinstance(pads, list):
            raise ValueError(f"Pin {pin} must map to an array of pad numbers.")
        pins[pin] = tuple(pads)
    return FootprintBinding(data["source"], pins, data["excluded"])


def _read_project_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(_PROJECT_LIMIT + 1)
    if len(raw) > _PROJECT_LIMIT:
        raise ValueError("PCB project exceeds the maximum settings file size.")
    return raw


def pcb_project_revision(path: str | Path) -> str | None:
    """@brief Read a PCB settings revision for an expected-write comparison.

    @param path PCB settings file, which can be absent.
    @return Content digest or None if the file does not exist.
    """
    try:
        return sha256(_read_project_bytes(Path(path))).hexdigest()
    except FileNotFoundError:
        return None


@contextmanager
def pcb_project_write(path: str | Path, expected_revision: str | None, *, revision_reader=pcb_project_revision) -> Iterator[None]:
    """@brief Serialize writes from cooperating PCB editors and reject obsolete settings.

    @param path PCB settings file associated with the write and board update.
    @param expected_revision Snapshot revision or None for a project that has never been saved.
    @param revision_reader Optional digest reader for larger board files sharing this lock mechanism.
    @return Context holding the native file lock until all board and settings changes finish.
    """
    file = Path(path)
    directory = file.parent.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with file_write_lock(file, namespace="pcb",
                         conflict_message="The PCB project is being changed by another editor. Try again."):
        if revision_reader(file) != expected_revision:
            raise ValueError("The PCB project settings changed on disk. Reopen the project before saving or updating.")
        yield


def load_pcb_project_snapshot(path: str | Path) -> tuple[PcbProject, str]:
    """@brief Read validated project settings and the revision of the same file content.

    @param path Saved PCB settings file.
    @return The PCB project and the content digest used for subsequent guarded writes.
    """
    raw = _read_project_bytes(Path(path))
    try:
        envelope = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("PCB settings must be valid UTF-8 JSON.") from error
    if not isinstance(envelope, dict) or envelope.keys() != {"schemaVersion", "project"}:
        raise ValueError("Invalid PCB project settings document.")
    if type(envelope["schemaVersion"]) is not int or envelope["schemaVersion"] != 1:
        raise ValueError("Unsupported PCB project settings version.")
    data = envelope["project"]
    if not isinstance(data, dict) or data.keys() != {"name", "width", "height", "bindings"} or not isinstance(data["bindings"], dict):
        raise ValueError("Invalid PCB project fields.")
    bindings = {identity: _load_binding(binding) for identity, binding in data["bindings"].items()}
    project = PcbProject(data["name"], data["width"], data["height"], bindings)
    _validate_settings(project)
    return project, sha256(raw).hexdigest()


def load_pcb_project(path: str | Path) -> PcbProject:
    """@brief Read an independent, bounded PCB project settings document.

    @param path Saved PCB settings file.
    @return The validated project and any unfinished footprint assignments.
    """
    return load_pcb_project_snapshot(path)[0]


def _physical_pin(pin: dict) -> bool:
    return pin.get("schematicOnly") is not True and not str(pin["electricalType"]).startswith("virtual-")


def _physical_wires(circuit: dict, definitions: dict) -> list[dict]:
    bench = {part["id"] for part in circuit["components"] if part["kind"] in BENCH_KINDS}
    nonphysical = {(identity, pin["id"]) for identity, definition in definitions.items()
                   for pin in definition["pins"] if identity in bench or not _physical_pin(pin)}
    return [wire for wire in circuit["wires"]
            if endpoint_key(wire["from"]) not in nonphysical and endpoint_key(wire["to"]) not in nonphysical]


def _can_assign_footprint(model: str, definition: dict) -> bool:
    return (model not in LOGICAL_CONNECTION_KINDS and model not in _VIRTUAL_INSTRUMENTS
            and definition.get("kicadOnBoard") is not False)


def footprint_component_catalog(definitions: dict[str, dict]) -> dict[str, dict]:
    """@brief Describe every schematic library entry for the footprint editor.
    @param definitions Detached definitions from the host component registry.
    @return A catalog by component ID, with physical terminals and assignment eligibility.
    """
    catalog = {}
    for kind, definition in definitions.items():
        model = definition.get("engineKind", kind)
        properties = definition["defaultProperties"]
        template_kind = definition.get("footprintCatalogKind")
        eligible = _can_assign_footprint(model, definition)
        pins = [pin for pin in definition["pins"] if eligible and _physical_pin(pin)]
        if eligible and not (pins or definition.get("schematicOnly")):
            eligible = catalog_footprint_for(kind, model, properties, (), template_kind=template_kind) is not None
        row = {"name": definition["name"], "category": catalog_category(definition["category"]), "pins": pins,
               "model": model, "properties": properties, "footprintEligible": eligible}
        if eligible and definition.get("kicadFootprint"):
            row["kicadFootprint"] = definition["kicadFootprint"]
        if eligible and template_kind:
            row["footprintCatalogKind"] = template_kind
        catalog[kind] = row
    return catalog


def _part_rows(circuit: dict, definitions: dict, physical_wires: list[dict],
               default_bindings: Mapping[str, FootprintBinding]) -> list[dict]:
    used_pins = {endpoint_key(wire[end]) for wire in physical_wires for end in ("from", "to")}
    catalog = footprint_catalog()
    rows = []
    for part in circuit["components"]:
        identity, kind = part["id"], part["kind"]
        definition = definitions[identity]
        model = definition.get("engineKind", kind)
        if not _can_assign_footprint(model, definition):
            continue
        pins = [{"id": pin["id"], "label": pin.get("displayLabel", pin["label"]),
                 "used": (identity, pin["id"]) in used_pins} for pin in definition["pins"]
                if _physical_pin(pin)]
        properties = part["properties"]
        strip = model == "ws2812" and properties.get("count", 1) != 1
        template_kind = definition.get("footprintCatalogKind")
        entry = catalog_footprint_for(kind, model, properties, (pin["id"] for pin in pins), template_kind=template_kind)
        saved = default_bindings.get(kind)
        if not pins and saved is None and (entry is None or entry.mounting != "mechanical"):
            continue
        binding = FootprintBinding(entry.board_source, dict(entry.pins)) if entry else None
        label, note = (entry.label, entry.note) if entry else ("", "")
        actual = {**definition["defaultProperties"], **properties}
        reference_differs = entry and any(actual.get(key) != value for key, value in entry.model_properties.items())
        configuration_warning = ""
        if reference_differs:
            if model == CAPACITOR_MODEL:
                configuration_warning = "The nominal value or voltage rating differs from this reference. Confirm the package and lead pitch."
            else:
                configuration_warning = "The modeled coil differs from this reference part. Verify the relay variant before assigning it."
        value = component_captions(part, definition)[1] if model == CAPACITOR_MODEL else None
        suggested = (binding if entry and entry.mounting != "connector" and entry.kind in (kind, template_kind)
                     and not configuration_warning else None)
        if saved is not None:
            issue = footprint_binding_error(saved)
            if issue or not saved.source or saved.excluded:
                raise ValueError(f"Invalid saved footprint assignment for {kind}: {issue or 'a footprint source is required.'}")
            if entry and (entry.mounting == "connector" or (configuration_warning and entry.matches_source(saved.source))):
                # A local alternative still needs physical review when the verified model is an off-board connector.
                binding, suggested = saved, None
                if not entry.matches_source(saved.source):
                    label = Path(saved.source).name if saved.source.casefold().endswith(
                        (_NATIVE_FOOTPRINT_SUFFIX, ".kicad_mod")
                    ) else saved.source
                    note = "Verify this saved footprint and its wiring for the off-board hardware."
            else:
                suggested = saved
        rows.append({"id": identity, "kind": kind, "name": definition["name"], "label": part["label"], "pins": pins,
                     "value": value,
                     "suggested": suggested, "saved_binding": saved, "catalog_binding": binding,
                     "catalog_mounting": entry.mounting if entry else "",
                     "catalog_label": label, "catalog_note": note,
                     "catalog_configuration_warning": configuration_warning,
                     "catalog_profile": entry,
                     "single_pixel_profile": catalog["ws2812"] if strip else None})
    return rows


def pcb_parts(circuit: dict, registry: ComponentRegistry, *,
              default_bindings: Mapping[str, FootprintBinding] | None = None) -> list[dict]:
    """@brief List placeable circuit instances and terminals for the footprint chooser.

    @param circuit Valid simulation circuit with stable instance IDs.
    @param registry Component registry that defines electrical and virtual terminals.
    @param default_bindings Optional local package and pad choices keyed by component kind.
    @return Part rows with named pins and supported package suggestions, when available.
    """
    definitions = {part["id"]: registry.get(part["kind"]) for part in circuit["components"]}
    return _part_rows(circuit, definitions, _physical_wires(circuit, definitions), default_bindings or {})


def catalog_assignment_candidates(parts: list[dict], bindings: Mapping[str, FootprintBinding]) -> list[dict]:
    """@brief Find parts whose catalog footprints can fill missing assignments.
    @param parts Rows returned by pcb_parts for the current simulation.
    @param bindings Explicit choices keyed by simulation component ID.
    @return Compatible parts without an explicit choice or a saved suggestion.
    """
    candidates = []
    for part in parts:
        binding = bindings.get(part["id"], FootprintBinding())
        if (part.get("catalog_binding") and not part.get("catalog_configuration_warning")
                and not (part.get("saved_binding") and part.get("suggested"))
                and not binding.source and not binding.excluded):
            candidates.append(part)
    return candidates


def _footprint_pin_map(part: dict, binding: FootprintBinding, *, use_native_mapping: bool = True) -> dict[str, tuple[str, ...]]:
    source = binding.source
    if not source:
        raise ValueError("Choose a footprint.")
    pins = binding.pins
    available = {pin["id"] for pin in part["pins"]}
    if source.lower().endswith((_NATIVE_FOOTPRINT_SUFFIX, ".kicad_mod")):
        path = Path(source)
        if not path.is_file():
            raise ValueError(f"The footprint file does not exist: {path}")
        if source.lower().endswith(_NATIVE_FOOTPRINT_SUFFIX):
            native = load_footprint(path)
            if native.component_kind != part["kind"]:
                raise ValueError(f"The footprint is for component kind '{native.component_kind}', expected '{part['kind']}'.")
            issues = validate_footprint(native, available if use_native_mapping else None)
            if issues:
                raise ValueError(issues[0])
            copper_pads = {pad.number for pad in native.pads if pad.kind != "mounting_hole"}
            if not pins and use_native_mapping:
                assigned: dict[str, list[str]] = {}
                for pad in native.pads:
                    if pad.pin_id:
                        assigned.setdefault(pad.pin_id, []).append(pad.number)
                pins = {pin: tuple(numbers) for pin, numbers in assigned.items()}
            unknown = {pad for pads in pins.values() for pad in pads} - copper_pads
            if unknown:
                raise ValueError(f"Pads absent from the footprint: {', '.join(sorted(unknown))}.")
    elif not _LIBRARY_FOOTPRINT.fullmatch(source) or any(piece in (".", "..") for piece in source.split(":")):
        raise ValueError("Use a KiCad Library:Footprint ID or a local footprint file.")
    unknown_pins = pins.keys() - available
    if unknown_pins:
        raise ValueError(f"Unknown simulator pins: {', '.join(sorted(unknown_pins))}.")
    missing = [pin["id"] for pin in part["pins"] if pin["used"] and pin["id"] not in pins]
    if missing:
        raise ValueError(f"Map the connected pins to pads: {', '.join(missing)}.")
    return pins


def _net_name(pads: list[tuple[str, str]]) -> str:
    normalized = json.dumps(pads, ensure_ascii=False, separators=(",", ":"))
    return "SIM_" + sha256(normalized.encode("utf-8")).hexdigest()[:20].upper()


def _derive_board_nets(nets: list[dict], parts: dict, mappings: dict, wired: set[tuple[str, str]],
                       imported_stacks: set[tuple[str, str]], supplemental: dict, components: dict) -> None:
    pads_by_net = {}
    for net in nets:
        added_pads = supplemental.get(net["id"], ())
        members = [endpoint_key(endpoint) for endpoint in net["endpoints"]
                   if endpoint["componentId"] in mappings]
        if not added_pads and not imported_stacks.intersection(members) and (
            len(members) < 2 or not wired.intersection(members)
        ):
            continue
        pads = {(part_id, pad) for part_id, pin in members for pad in mappings[part_id].get(pin, ())}
        pads.update(added_pads)
        if len(pads) >= 2:
            pads_by_net[net["id"]] = pads
    named_pairs = differential_pair_board_names(nets, components, pads_by_net)
    for net_id, pads in pads_by_net.items():
        name = named_pairs.get(net_id) or _net_name(sorted(pads))
        for part_id, number in pads:
            parts[part_id]["pads"][number] = name


def build_board_plan(circuit: dict, registry: ComponentRegistry, pcb_project: PcbProject, *,
                     default_bindings: Mapping[str, FootprintBinding] | None = None) -> dict:
    """@brief Construct a board update from validated physical pins and stable connections.

    @param circuit Simulation circuit including explicit wires, junctions and named ports.
    @param registry Registered components and their electrical metadata.
    @param pcb_project Board outline settings, package assignments, and pin maps.
    @param default_bindings Optional saved package defaults, subordinate to PCB project instance assignments.
    @return Detached KiCad adapter inputs with diagnostics for omitted instruments.
    """
    _validate_settings(pcb_project)
    circuit = parse_project(json.dumps(circuit, allow_nan=False), registry)
    definitions = {part["id"]: registry.get(part["kind"]) for part in circuit["components"]}
    references = {part["id"]: part["properties"].get("designator") for part in circuit["components"]}
    physical_wires = _physical_wires(circuit, definitions)
    rows = _part_rows(circuit, definitions, physical_wires, default_bindings or {})
    logical_only = {part["id"] for part in circuit["components"]
                    if part["kind"] not in BENCH_KINDS
                    and (definitions[part["id"]].get("engineKind", part["kind"]) in LOGICAL_CONNECTION_KINDS
                         or definitions[part["id"]].get("kicadOnBoard") is False)}
    bindings = {row["id"]: pcb_project.bindings.get(row["id"], row["suggested"] or FootprintBinding()) for row in rows}
    included = {identity for identity, binding in bindings.items() if not binding.excluded}
    kept_ids = included | logical_only
    filtered = {**circuit, "components": [part for part in circuit["components"] if part["id"] in kept_ids],
                "wires": [wire for wire in physical_wires if all(wire[end]["componentId"] in kept_ids for end in ("from", "to"))]}
    errors = [issue["message"] for issue in validate_circuit(filtered, registry) if issue["severity"] == "error"]
    if errors:
        raise ValueError("Resolve circuit electrical errors before updating the PCB. " + " ".join(errors[:5]))

    nets = build_nets(filtered, registry)
    groups = {endpoint_key(endpoint): net["id"] for net in nets for endpoint in net["endpoints"]}
    parts, mappings, issues, warnings = {}, {}, [], []
    annotated = set()
    for row in rows:
        identity = row["id"]
        if identity not in included:
            continue
        binding = bindings[identity]
        try:
            if row["single_pixel_profile"] and row["single_pixel_profile"].matches_source(binding.source):
                raise ValueError("The 5050 footprint fits one LED. Choose the strip connector for this multi-pixel part.")
            use_native_mapping = identity in pcb_project.bindings or binding is not row["saved_binding"]
            pins = _footprint_pin_map(row, binding, use_native_mapping=use_native_mapping)
            owners = {}
            for pin, numbers in pins.items():
                for number in numbers:
                    group = groups[identity, pin]
                    if number in owners and owners[number] != group:
                        raise ValueError(f"Pad {number} is assigned to pins on different nets.")
                    owners[number] = group
        except (OSError, ValueError) as error:
            issues.append(f"{row['label'] or row['name']}: {error}")
            continue
        model = definitions[identity].get("engineKind", row["kind"])
        profile = row["catalog_profile"]
        connector = profile is not None and profile.mounting == "connector" and (
            profile.matches_source(binding.source) or binding == row["saved_binding"]
        )
        configuration_warning = row["catalog_configuration_warning"]
        if connector or (configuration_warning and profile.matches_source(binding.source)):
            note = " ".join(filter(None, (row["catalog_note"], configuration_warning)))
            warnings.append(f"{row['label'] or row['name']} uses {row['catalog_label']}. {note}")
        mappings[identity] = pins
        reference = (definitions[identity].get("kicadReference")
                     or _REFERENCE_PREFIXES.get(row["kind"], _REFERENCE_PREFIXES.get(model, "U")))
        if connector or (profile is not None and profile.kind.startswith(("terminal-", "relimate-"))):
            reference = "J"
        parts[identity] = {"id": identity, "label": row["value"] or row["label"] or row["name"], "kind": row["kind"],
                           "reference_prefix": reference, "footprint": binding.source,
                           "pads": {}, "mapped_pads": sorted(owners)}
        designator = references[identity]
        if valid_designator(designator):
            designator = designator.strip().upper()
            if designator in annotated:
                issues.append(f"Duplicate schematic designator {designator}. Reannotate the schematic before updating the PCB.")
            annotated.add(designator)
            parts[identity]["reference"] = designator
    if issues:
        remainder = f"\n{len(issues) - 12} more footprint assignments need attention." if len(issues) > 12 else ""
        raise ValueError("\n".join(issues[:12]) + remainder)
    wired = {endpoint_key(wire[end]) for wire in filtered["wires"] for end in ("from", "to")}
    imported_stacks = {(identity, pin["id"]) for identity in parts for pin in definitions[identity]["pins"]
                       if len(pin.get("padNumbers", ())) > 1}
    retained_components = {part["id"]: part for part in filtered["components"]}
    supplemental, power_warnings = add_power_entries(nets, retained_components, definitions, parts, mappings)
    _derive_board_nets(nets, parts, mappings, wired, imported_stacks, supplemental, retained_components)
    warnings.extend(power_warnings)
    if len(physical_wires) != len(circuit["wires"]):
        warnings.append("Wires to virtual or schematic-only pins were left out of the PCB connections.")
    wired_ids = {wire[end]["componentId"] for wire in physical_wires for end in ("from", "to")}
    bench_wired_ids = {wire[end]["componentId"] for wire in circuit["wires"] for end in ("from", "to")}
    for part in circuit["components"]:
        identity, kind = part["id"], part["kind"]
        if identity in kept_ids:
            continue
        if identity in bindings:
            warning = f"{part['label'] or kind} was excluded from the PCB."
        elif definitions[identity].get("engineKind", kind) in _VIRTUAL_INSTRUMENTS:
            warning = f"Simulator instrument {part['label'] or kind} was left out of the PCB."
        else:
            continue
        if identity in wired_ids or kind in BENCH_KINDS and identity in bench_wired_ids:
            warning += " Review the connections that ended at this part."
        warnings.append(warning)
    return {"name": pcb_project.name, "width": float(pcb_project.width), "height": float(pcb_project.height),
            "parts": list(parts.values()), "warnings": warnings}
