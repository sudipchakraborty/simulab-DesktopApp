"""@brief Native footprint persistence and KiCad footprint library export."""

from collections.abc import Iterable
from dataclasses import asdict, fields
import json
import math
from pathlib import Path

from ..core.local_files import write_atomic_text
from .model import _DECIMAL_PLACES, Footprint, Pad, validate_footprint


_SCHEMA_VERSION = 1
_MAX_FILE_BYTES = 1_000_000
_FOOTPRINT_FIELDS = frozenset(field.name for field in fields(Footprint))
_LEGACY_FOOTPRINT_FIELDS = _FOOTPRINT_FIELDS - {"body_line_width"}
_PAD_FIELDS = frozenset(field.name for field in fields(Pad))
_LEGACY_PAD_FIELDS = _PAD_FIELDS - {"corner_ratio"}
_PAD_TYPES = {"through_hole": "thru_hole", "smd": "smd", "mounting_hole": "np_thru_hole"}


def _require_valid(footprint: Footprint, pin_ids: Iterable[str] | None = None) -> None:
    issues = validate_footprint(footprint, pin_ids)
    if issues:
        raise ValueError(issues[0])


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate footprint field '{key}'.")
        result[key] = value
    return result


def load_footprint(path: str | Path) -> Footprint:
    """@brief Read a bounded, versioned native footprint document with its pin mapping.

    @param path A local SimuLab footprint JSON file.
    @return Immutable geometry with the stable host component and pin IDs.
    @exception ValueError Invalid file version, schema, encoding or geometry.
    @exception OSError The file could not be read.
    """
    with Path(path).expanduser().open("rb") as stream:
        raw = stream.read(_MAX_FILE_BYTES + 1)
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("Footprint exceeds the maximum file size.")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Footprint must be a valid UTF-8 JSON document.") from error
    if not isinstance(data, dict):
        raise ValueError("Expected a footprint document object.")
    version = data.pop("schema_version", None)
    if type(version) is not int or version != _SCHEMA_VERSION:
        raise ValueError("Unsupported footprint schema version.")
    if data.keys() not in (_FOOTPRINT_FIELDS, _LEGACY_FOOTPRINT_FIELDS) or not isinstance(data["pads"], list):
        raise ValueError("Invalid footprint fields.")
    pads = []
    for row, pad in enumerate(data["pads"], start=1):
        if not isinstance(pad, dict) or pad.keys() not in (_PAD_FIELDS, _LEGACY_PAD_FIELDS):
            raise ValueError(f"Row {row}: invalid pad fields.")
        pads.append(Pad(**pad))
    data["pads"] = tuple(pads)
    footprint = Footprint(**data)
    _require_valid(footprint)
    return footprint


def save_footprint(path: str | Path, footprint: Footprint, pin_ids: Iterable[str] | None = None) -> None:
    """@brief Atomically store a validated footprint as editable SimuLab JSON.

    @param path Output path chosen by the host.
    @param footprint Package geometry and optional pin bindings to save.
    @param pin_ids Optional host pin IDs used to validate mappings.
    """
    _require_valid(footprint, pin_ids)
    data = {"schema_version": _SCHEMA_VERSION, **asdict(footprint)}
    if footprint.body_line_width == 0.1:
        del data["body_line_width"]
    for pad in data["pads"]:
        if pad["corner_ratio"] == Pad.corner_ratio:
            del pad["corner_ratio"]
    write_atomic_text(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def _quote(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _mm(value: float) -> str:
    text = f"{value:.{_DECIMAL_PLACES}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _kicad_pad(pad: Pad) -> str:
    surface_mount = pad.kind == "smd"
    position = f"(at {_mm(pad.x)} {_mm(pad.y)} {_mm(pad.rotation)})"
    size = f"(size {_mm(pad.width)} {_mm(pad.height)})"
    hole = "" if surface_mount else f" (drill {_mm(pad.drill)})"
    layers = '"F.Cu" "F.Paste" "F.Mask"' if surface_mount else '"*.Cu" "*.Mask"'
    corners = f" (roundrect_rratio {_mm(pad.corner_ratio)})" if pad.shape == "roundrect" else ""
    return f'  (pad {_quote(pad.number)} {_PAD_TYPES[pad.kind]} {pad.shape} {position} {size}{hole} (layers {layers}){corners})'


def _vertical_bounds(footprint: Footprint) -> tuple[float, float]:
    lower = -footprint.body_height / 2
    upper = footprint.body_height / 2
    for pad in footprint.pads:
        angle = math.radians(pad.rotation)
        radius = (abs(math.sin(angle)) * pad.width + abs(math.cos(angle)) * pad.height) / 2
        lower = min(lower, pad.y - radius)
        upper = max(upper, pad.y + radius)
    return lower, upper


def _kicad_property(key: str, text: str, y: float, layer: str) -> str:
    return (f'  (property "{key}" {_quote(text)} (at 0 {_mm(y)} 0) (layer "{layer}")\n'
            '    (effects (font (size 1 1) (thickness 0.15))))')


def export_kicad_footprint(path: str | Path, footprint: Footprint, pin_ids: Iterable[str] | None = None) -> None:
    """@brief Atomically export a standalone KiCad library footprint.

    @param path Destination .kicad_mod file, normally inside a .pretty library directory.
    @param footprint Valid physical geometry. SimuLab logical bindings stay in native JSON.
    @param pin_ids Optional host pin IDs used to validate mappings before export.
    """
    _require_valid(footprint, pin_ids)
    target = Path(path)
    if target.suffix.lower() != ".kicad_mod":
        raise ValueError("KiCad footprints use the .kicad_mod extension.")
    lines = [f"(footprint {_quote(footprint.name)}", "  (version 20240108)",
             "  (generator simulab_desktop)", '  (layer "F.Cu")']
    if footprint.description:
        lines.append(f"  (descr {_quote(footprint.description)})")
    lower, upper = _vertical_bounds(footprint)
    lines.append(_kicad_property("Reference", "REF**", lower - 1, "F.SilkS"))
    lines.append(_kicad_property("Value", footprint.name, upper + 1, "F.Fab"))
    kinds = {pad.kind for pad in footprint.pads}
    if "through_hole" in kinds:
        lines.append("  (attr through_hole)")
    elif "smd" in kinds:
        lines.append("  (attr smd)")
    if footprint.body_width:
        half_width = footprint.body_width / 2
        half_height = footprint.body_height / 2
        lines.append(f"  (fp_rect (start {_mm(-half_width)} {_mm(-half_height)})"
                     f" (end {_mm(half_width)} {_mm(half_height)})"
                     f' (stroke (width {_mm(footprint.body_line_width)}) (type default)) (fill none) (layer "F.Fab"))')
    lines.extend(_kicad_pad(pad) for pad in footprint.pads)
    write_atomic_text(target, "\n".join([*lines, ")", ""]))
