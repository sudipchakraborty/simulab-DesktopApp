"""@brief Load verified package choices and export a KiCad footprint library."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
from pathlib import Path
import re
import tempfile
from types import MappingProxyType

from ..core.capacitors import CAPACITOR_FOOTPRINT_ALIASES
from ..core.variants import GROUPED_N16R8_KIND, N16R8_KIND
from ..paths import resource_path
from .files import export_kicad_footprint, load_footprint


_BUILTIN_DIRECTORY = resource_path("pcb-footprints")
_PROFILE_FILES = ("controllers.json", "devices.json", "harnesses.json")
_PERIPHERAL_PROFILES = "peripherals.json"
_KIND = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_PIN = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_STOCK = re.compile(r"([A-Za-z0-9_.+-]+):([A-Za-z0-9_.+()\- ]+)")
_NATIVE = re.compile(r"native:([\w.-]+\.simulab-footprint\.json)", re.ASCII)
_HEADER = re.compile(r'\A\s*\(footprint\s+(?:"(?:[^"\\]|\\.)*"|[^\s()]+)')


@dataclass(frozen=True)
class CatalogFootprint:
    """@brief One electrical package, connector, or pinless mechanical footprint.
    @param model_properties Numeric model values required for automatic package selection.
    @param native_kind Canonical component kind for shared native geometry.
    """

    kind: str
    label: str
    source: str
    mounting: str
    pins: Mapping[str, tuple[str, ...]]
    note: str
    evidence: tuple[str, ...]
    model_properties: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))
    native_kind: str | None = None

    @property
    def board_source(self) -> str:
        """@brief Return the stable source ID written to a PCB project."""
        return f"SimuLabCatalog:{self.native_kind or self.kind}" if self.source.startswith("native:") else self.source

    def native_path(self, directory: Path = _BUILTIN_DIRECTORY) -> Path | None:
        """@brief Resolve a bundled native design under the injected catalog directory."""
        match = _NATIVE.fullmatch(self.source)
        return directory / match[1] if match else None

    def matches_source(self, source: str) -> bool:
        """@brief Recognize the catalog choice by its ID, stock path or exported path."""
        if source == self.board_source:
            return True
        path = Path(source)
        stock = _STOCK.fullmatch(self.source)
        if stock and (path.parent.name.casefold(), path.name.casefold()) == (
            f"{stock[1]}.pretty".casefold(), f"{stock[2]}.kicad_mod".casefold(),
        ):
            return True
        return (path.parent.name.casefold() == "simulab.pretty" and path.name.casefold() == f"{self.kind}.kicad_mod"
                and (path.parent.parent / "pin-maps.json").is_file())


def _decode_entry(kind: str, data: dict) -> CatalogFootprint:
    if not _KIND.fullmatch(kind) or not isinstance(data, dict) or set(data) - {
        "label", "source", "mounting", "pins", "note", "evidence", "modelProperties",
    }:
        raise ValueError(f"Invalid footprint profile for {kind}.")
    label, source, mounting, pins, note, evidence = (data.get(key) for key in (
        "label", "source", "mounting", "pins", "note", "evidence",
    ))
    if not all(isinstance(value, str) and value.strip() and value.isprintable() for value in (label, source, note)):
        raise ValueError(f"Missing footprint source or description for {kind}.")
    stock = _STOCK.fullmatch(source)
    if mounting not in ("direct", "connector", "mechanical") or (
        not _NATIVE.fullmatch(source) and (not stock or any(group in (".", "..") for group in stock.groups()))
    ):
        raise ValueError(f"Invalid footprint source or mounting type for {kind}.")
    has_electrical_pins = mounting != "mechanical"
    if not isinstance(pins, dict) or bool(pins) != has_electrical_pins or any(
        not _PIN.fullmatch(pin) or not isinstance(pads, list) or not pads
        or any(not isinstance(pad, str) or not pad or pad != pad.strip() or not pad.isprintable() for pad in pads)
        or len(pads) != len(set(pads)) for pin, pads in pins.items()
    ):
        raise ValueError(f"Invalid pad mapping for {kind}.")
    if evidence is None:
        evidence = []
    if not isinstance(evidence, list) or any(not isinstance(url, str) or not url.startswith("https://") for url in evidence):
        raise ValueError(f"Invalid source references for {kind}.")
    model_properties = data.get("modelProperties", {})
    if not isinstance(model_properties, dict) or any(
        not _PIN.fullmatch(key) or type(value) not in (int, float) or not -1e12 <= value <= 1e12
        for key, value in model_properties.items()
    ):
        raise ValueError(f"Invalid model properties for {kind}.")
    pin_map = MappingProxyType({pin: tuple(pads) for pin, pads in pins.items()})
    return CatalogFootprint(kind, label, source, mounting, pin_map, note, tuple(evidence), MappingProxyType(model_properties))


@lru_cache(maxsize=4)
def footprint_catalog(directory: str | Path = _BUILTIN_DIRECTORY) -> Mapping[str, CatalogFootprint]:
    """@brief Load the built-in PCB footprints or an explicitly supplied catalog directory.

    @param directory Location of the profile JSON files and any native footprint designs.
    @return Read-only index keyed by the simulator's component kind.
    """
    directory = Path(directory)
    profiles = {}
    files = _PROFILE_FILES
    if directory == _BUILTIN_DIRECTORY or (directory / _PERIPHERAL_PROFILES).is_file():
        files += (_PERIPHERAL_PROFILES,)
    for filename in files:
        data = json.loads((directory / filename).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError(f"Invalid footprint catalog file {filename}.")
        for kind, entry in data.items():
            if kind in profiles:
                raise ValueError(f"Duplicate footprint catalog entry for {kind}.")
            profiles[kind] = _decode_entry(kind, entry)
    for alias, reference in CAPACITOR_FOOTPRINT_ALIASES.items():
        if alias not in profiles and reference in profiles:
            profiles[alias] = replace(profiles[reference], kind=alias)
    if GROUPED_N16R8_KIND not in profiles and N16R8_KIND in profiles:
        # Both schematic presentations describe the same physical controller.
        profiles[GROUPED_N16R8_KIND] = replace(profiles[N16R8_KIND], kind=GROUPED_N16R8_KIND, native_kind=N16R8_KIND)
    return MappingProxyType(profiles)


def catalog_footprint_for(kind: str, model: str, properties: Mapping[str, object],
                          pin_ids: Iterable[str], *, template_kind: str | None = None) -> CatalogFootprint | None:
    """@brief Find the verified package profile for a simulator kind and its active terminal IDs.
    @param kind Specific registered component kind.
    @param model Built-in simulation model behind the component.
    @param properties Active defaults or instance settings used to distinguish variants.
    @param pin_ids The component's physical pin IDs, excluding virtual terminals.
    @param template_kind Optional verified catalog component from which this part was authored.
    @return A package profile with matching pins, or None when it requires manual assignment.
    """
    catalog = footprint_catalog()
    if model == "ws2812" and properties.get("count", 1) != 1:
        entry = catalog.get("ws2812-strip")
    else:
        template = catalog.get(template_kind) if isinstance(template_kind, str) else None
        entry = catalog.get(kind) or template or catalog.get(model)
    return entry if entry is not None and entry.pins.keys() == set(pin_ids) else None


def _copy_stock_geometry(entry: CatalogFootprint, root: Path, destination: Path) -> None:
    library, name = entry.source.split(":", 1)
    source = root / f"{library}.pretty" / f"{name}.kicad_mod"
    if not source.is_file():
        raise FileNotFoundError(f"{entry.label} requires the KiCad library footprint {entry.source}.")
    content, count = _HEADER.subn(f'(footprint "{destination.stem}"', source.read_text(encoding="utf-8-sig"), count=1)
    if count != 1:
        raise ValueError(f"Could not read the footprint header for {entry.source}.")
    destination.write_text(content, encoding="utf-8", newline="\n")


def export_footprint_library(
    destination: str | Path, stock_root: str | Path, *, directory: str | Path = _BUILTIN_DIRECTORY,
) -> Path:
    """@brief Create a standalone KiCad .pretty folder and accompanying pin maps.

    @param destination New directory in which to place the exported collection.
    @param stock_root Installed KiCad footprint library directory.
    @param directory Catalog profile location injected for reuse and testing.
    @return Directory containing SimuLab.pretty and its matching manifest.
    """
    target, stock_root, directory = Path(destination), Path(stock_root), Path(directory)
    if target.exists():
        raise FileExistsError(f"The footprint library folder already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".simulab-footprints-", dir=target.parent) as temporary:
        staged = Path(temporary) / "bundle"
        library = staged / "SimuLab.pretty"
        library.mkdir(parents=True)
        records = {}
        for kind, entry in sorted(footprint_catalog(directory).items()):
            filename = f"{kind}.kicad_mod"
            native = entry.native_path(directory)
            if native is None:
                _copy_stock_geometry(entry, stock_root, library / filename)
            else:
                footprint = load_footprint(native)
                if footprint.component_kind != (entry.native_kind or kind):
                    raise ValueError(f"{entry.label} has a mismatched native component kind.")
                export_kicad_footprint(library / filename, replace(footprint, name=kind), entry.pins)
            records[kind] = {
                "file": filename, "label": entry.label, "source": entry.source, "mounting": entry.mounting,
                "pins": dict(entry.pins), "note": entry.note, "evidence": entry.evidence,
            }
            if entry.model_properties:
                records[kind]["modelProperties"] = dict(entry.model_properties)
        (staged / "pin-maps.json").write_text(
            json.dumps({"schemaVersion": 1, "footprints": records}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        (staged / "README.md").write_text(_library_readme(records), encoding="utf-8", newline="\n")
        if target.exists():
            raise FileExistsError(f"The footprint library folder already exists: {target}")
        staged.rename(target)
    return target


def _library_readme(records: dict) -> str:
    rows = [f"| `{kind}` | {entry['label']} | {entry['mounting'].title()} | {entry['note']} |" for kind, entry in records.items()]
    return "\n".join([
        "# SimuLab PCB footprint library", "",
        "Add `SimuLab.pretty` to the project or global footprint libraries in KiCad. `pin-maps.json` gives the simulator pin-to-pad assignments and package references.",
        "",
        "Direct footprints specify a reference package or a carrier for the listed board. Connector footprints use the documented SimuLab wiring order. Mechanical footprints contain no electrical pad mappings. Choose mating hardware rated for the application and check the exact part before fabrication.",
        "", "| SimuLab kind | Package | Mounting | Fit and wiring |", "| --- | --- | --- | --- |", *rows, "",
        "## Attribution", "",
        "Stock footprint geometry comes from the installed KiCad libraries and was copied under SimuLab component filenames. The manifest records the individual upstream footprint IDs. KiCad library contributors distribute that geometry under Creative Commons Attribution-ShareAlike 4.0 with the KiCad exception. [KiCad library license and exception](https://www.kicad.org/libraries/license/) · [License text](https://creativecommons.org/licenses/by-sa/4.0/legalcode)", "",
    ])
