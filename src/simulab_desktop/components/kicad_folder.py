"""@brief Import selected KiCad folders through the native component and footprint stores."""

from dataclasses import dataclass, replace
from hashlib import sha256
import os.path
from pathlib import Path
import re

from .design import ComponentDesign, component_definition
from .kicad_import import bind_kicad_model, kicad_symbol_design
from .kicad_symbols import KiCadSymbolLibrary


# Verified against the pin labels in the Kicad-Library symbol file. Other libraries
# must supply their own mapping even when a part happens to share the same name.
_MODULE_MODELS = {
    "16_Channel_Analog_": ("mux4067", {"SIG": "COM"}),
    "COMMUNICATION_MODULE": ("rs485-module", {"<RD(RXD)": "RO", ">DI(TXD)": "DI"}),
    "CON": ("terminal-3", {}),
    "MAX 98357A": ("max98357a", {"LRC": "LRCLK", "Vin": "VIN", "+": "SPK_POS", "-": "SPK_NEG"}),
    "MICROSD_CARD": ("microsd-module", {}),
}

_MODULE_FOOTPRINTS = {
    "BUZER_MODULE_": "BUZZER MODULE_MH-FMD",
    "COMMUNICATION_MODULE": "RS485-TTL Module",
    "MAX 98357A": "AMPLIFIER MAX98357A",
    "MICROSD_CARD": "MICROSD CARD ADAPTER",
    "YD-ESP32-S3-N16R8": "YD-ESP32-S3-N16R8",
}


@dataclass(frozen=True)
class KiCadFolderImport:
    """@brief Prepared component drafts, verified footprint names, and per-file failures."""

    designs: tuple[ComponentDesign, ...]
    footprints: int
    issues: tuple[str, ...]


def _kind(path: Path, name: str, unit: int, style: int) -> str:
    source = f"{path.stem.casefold()}\n{name}\n{unit}\n{style}"
    digest = sha256(source.encode("utf-8")).hexdigest()[:10]
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:46].rstrip("-") or "symbol"
    return f"kicad-{slug}-{digest}"


def _module_design(symbol, kind, models, footprints):
    design = kicad_symbol_design(symbol, kind)
    package = _MODULE_FOOTPRINTS.get(symbol.name)
    pads = {number for pin in symbol.pins for number in pin.pad_numbers}
    candidate = [footprint for footprint in footprints if footprint.library.casefold() == "kicad-footprint"
                 and footprint.name == package and set(footprint.pads) == pads]
    if not design.kicad_footprint and len(candidate) == 1:
        design = replace(design, kicad_footprint=f"{candidate[0].library}:{candidate[0].name}")
    if profile := _MODULE_MODELS.get(symbol.name):
        model, renamed = profile
        definition = models.get(model)
        mapping = {pin.pin_id: renamed.get(pin.label, pin.label) for pin in design.pins}
        if definition and set(mapping.values()) == {pin["id"] for pin in definition["pins"]} and len(mapping) == len(definition["pins"]):
            design = bind_kicad_model(design, model, definition, mapping)
    if (symbol.name == "RTC_MODULE_3231" and "ds3231" in models
            and tuple(pin.label for pin in design.pins) == ("SCL", "SDA", "VCC", "GND", "GND", "VCC", "SDA", "SCL", "SQW", "32K")):
        design = bind_kicad_model(design, "ds3231", models["ds3231"],
                                  {pin.pin_id: pin.label for pin in design.pins}, shared_terminals=True)
    return design


def prepare_kicad_folder(directory, footprint_library, inspect_footprints, models) -> KiCadFolderImport:
    """@brief Discover a folder's KiCad assets and prepare one native part per symbol unit.
    @param directory User-selected root containing .kicad_sym, .pretty or .kicad_mod assets.
    @param footprint_library Injected managed footprint snapshot store.
    @param inspect_footprints Native KiCad validator accepting staged footprint files.
    @param models Detached catalog of genuine available SimuLab models.
    @return Detachable drafts, count of verified footprint copies and any import failures.
    """
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Choose an existing KiCad library folder.")
    files = sorted(path for path in root.rglob("*") if path.is_file() and not path.is_symlink())
    symbols = tuple(path for path in files if path.suffix.casefold() == ".kicad_sym")
    modules = tuple(path for path in files if path.suffix.casefold() == ".kicad_mod")
    if not symbols and not modules:
        raise ValueError("This folder contains no KiCad symbol or footprint files.")
    sources = {path.parent if path.parent.suffix.casefold() == ".pretty" else path for path in modules}
    designs, footprints, issues = [], [], []
    for source in sorted(sources):
        try:
            footprints.extend(footprint_library.import_path(source, inspect_footprints))
        except (OSError, RuntimeError, ValueError) as error:
            issues.append(f"{source.name}: {error}")
    for path in symbols:
        try:
            library = KiCadSymbolLibrary.load(path)
        except (OSError, ValueError) as error:
            issues.append(f"{path.name}: {error}")
            continue
        for name in library.names:
            try:
                variants = library.unit_styles(name)
                for unit, styles in enumerate(variants, 1):
                    if not styles:
                        continue
                    style = styles[0]
                    try:
                        symbol = library.symbol(name, unit=unit, style=style)
                        kind = _kind(path, name, unit, style)
                        if path.stem.casefold() == "kicad-library":
                            draft = _module_design(symbol, kind, models, footprints)
                        else:
                            draft = kicad_symbol_design(symbol, kind)
                        if len(variants) > 1:
                            suffix = f" · Unit {unit}"
                            draft = replace(draft, name=draft.name[:80 - len(suffix)] + suffix)
                        source = f"{os.path.normcase(str(path))}\n{name}\n{unit}\n{style}"
                        draft = replace(draft, kicad_origin=sha256(source.encode("utf-8")).hexdigest())
                        component_definition(draft, models.get(draft.model))
                        designs.append(draft)
                    except ValueError as error:
                        issues.append(f"{path.name} · {name} · unit {unit}: {error}")
            except ValueError as error:
                issues.append(f"{path.name} · {name}: {error}")
    return KiCadFolderImport(tuple(designs), len(footprints), tuple(issues))


def publish_kicad_folder(batch: KiCadFolderImport, component_library) -> tuple[tuple[str, ...], int, tuple[str, ...]]:
    """@brief Add verified drafts to the local palette and preserve existing work on reimport.
    @param batch Previously prepared KiCad asset collection.
    @param component_library Host-owned component library, called from its owning thread.
    @return Saved kinds, retained component count and all per-asset import failures.
    """
    saved, issues = [], list(batch.issues)
    retained = 0
    registered = set(component_library.registered_kinds)
    existing = component_library.designs
    origins = {item.kicad_origin for item in existing.values() if item.kicad_origin}
    for draft in batch.designs:
        if draft.kicad_origin and draft.kicad_origin in origins:
            retained += 1
            continue
        legacy = existing.get(draft.kind)
        adopt = legacy is not None and not legacy.kicad_origin and legacy == replace(draft, kicad_origin="")
        if not adopt and draft.kind in registered:
            kind = component_library.available_kind(f"{draft.kind[:50]}-{draft.kicad_origin[:8]}")
            draft = replace(draft, kind=kind)
        try:
            component_library.save(draft)
        except (OSError, ValueError) as error:
            issues.append(f"{draft.name}: {error}")
        else:
            registered.add(draft.kind)
            if draft.kicad_origin:
                origins.add(draft.kicad_origin)
            if adopt:
                retained += 1
            else:
                saved.append(draft.kind)
    return tuple(saved), retained, tuple(issues)
