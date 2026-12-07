"""@brief Resolve the physical footprint used by the editor and preserve native KiCad data."""

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from hashlib import file_digest
import os
from pathlib import Path

from .catalog import footprint_catalog
from .files import load_footprint
from .model import Footprint


@dataclass(frozen=True)
class KiCadPadGeometry:
    """@brief Geometry of one KiCad pad that can be updated in a native copy.

    @param index Position in KiCad's pad enumeration for this source revision.
    @param number Physical pad number. An unnumbered hole has an empty string.
    @param shape Supported KiCad pad shape.
    @param x X-coordinate in millimetres relative to the footprint origin.
    @param y Y-coordinate in millimetres relative to the footprint origin.
    @param width Pad width in millimetres.
    @param height Pad height in millimetres.
    @param rotation Counter-clockwise rotation in degrees.
    @param kind KiCad mounting type or surface-mount side.
    @param drill_width Horizontal drill dimension in millimetres. Zero for surface-mount pads.
    @param drill_height Vertical drill dimension in millimetres. Different dimensions produce a slot.
    @param corner_ratio Rounded rectangle radius relative to the smaller pad dimension.
    @param source_number Original pad number used with its index to guard against stale edits.
    """

    index: int
    number: str
    shape: str
    x: float
    y: float
    width: float
    height: float
    rotation: float
    kind: str | None = None
    drill_width: float | None = None
    drill_height: float | None = None
    corner_ratio: float | None = None
    source_number: str | None = None


@dataclass(frozen=True)
class KiCadOutline:
    """@brief Read-only footprint artwork for pad placement context.

    @param shape Line, rectangle, circle, arc, polygon, or Bézier.
    @param group Fabrication, silkscreen, courtyard, or board cutout.
    @param points Footprint-local control points in millimetres.
    @param stroke Stroke width in millimetres.
    """

    shape: str
    group: str
    points: tuple[tuple[float, float], ...]
    stroke: float


@dataclass(frozen=True)
class FootprintSource:
    """@brief An inspected physical footprint and its available editing representation.

    @param path The original local geometry file.
    @param footprint Exact structured SimuLab geometry for native JSON sources.
    @param pad_numbers Distinct numbered electrical pads present in the original.
    @param svg KiCad's SVG plot for KiCad library and imported sources.
    @param editable_pads Native KiCad pads available to change by geometry.
    @param source_digest Hash of the inspected native KiCad file.
    @param note Editing guidance for the geometry of this footprint.
    @param outlines Read-only footprint artwork for the pad editing canvas.
    """

    path: Path
    footprint: Footprint | None
    pad_numbers: tuple[str, ...]
    svg: bytes = b""
    editable_pads: tuple[KiCadPadGeometry, ...] = ()
    source_digest: str = ""
    note: str = ""
    outlines: tuple[KiCadOutline, ...] = ()


@lru_cache(maxsize=4)
def _installed_toolchain(bin_directory, _library_directory):
    from ..pcb.kicad import KiCadToolchain

    return KiCadToolchain.discover(bin_directory)


def installed_kicad_toolchain():
    """@brief Return the cached local toolchain for preview, editing, and library browsing."""
    return _installed_toolchain(os.getenv("SIMULAB_KICAD_BIN"), os.getenv("KICAD10_FOOTPRINT_DIR"))


@lru_cache(maxsize=12)
def _cached_kicad_preview(toolchain, path, digest):
    inspected = toolchain.preview_footprint(path)
    if inspected["digest"] != digest:
        raise ValueError("The KiCad footprint changed while it was loading. Load it again.")
    return inspected


def load_footprint_source(
    source: str | Path, component_kind: str, pins: Mapping[str, Iterable[str]] | None = None, *, toolchain=None,
) -> FootprintSource:
    """@brief Load exact pad geometry or a real KiCad top view for an assigned footprint.

    @param source A catalog ID, KiCad library ID, or local footprint filename.
    @param component_kind Component kind whose pin mapping is being edited.
    @param pins Optional current logical pin-to-pad assignment for native previews.
    @param toolchain Existing local KiCad instance. Native SimuLab files need none.
    @return The source with editable geometry where supported and verified pad identifiers.
    """
    value = str(source)
    if value.startswith("SimuLabCatalog:"):
        entry = footprint_catalog().get(value.partition(":")[2])
        path = entry.native_path() if entry else None
        if path is None:
            raise ValueError(f"Unknown native catalog footprint: {value}")
    else:
        path = Path(value).expanduser()
    if path.name.lower().endswith(".simulab-footprint.json"):
        footprint = load_footprint(path)
        if pins is not None:
            assignment = {number: pin for pin, numbers in pins.items() for number in numbers}
            footprint = replace(footprint, pads=tuple(
                replace(pad, pin_id=assignment.get(pad.number, "")) for pad in footprint.pads
            ))
        elif footprint.component_kind != component_kind:
            footprint = replace(footprint, pads=tuple(replace(pad, pin_id="") for pad in footprint.pads))
        footprint = replace(footprint, component_kind=component_kind)
        return FootprintSource(path.resolve(), footprint, tuple(pad.number for pad in footprint.pads if pad.number))

    selected = toolchain or installed_kicad_toolchain()
    path = selected.footprint_path(value)
    if toolchain is None:
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        inspected = _cached_kicad_preview(selected, path, digest)
    else:
        inspected = selected.preview_footprint(path)
    editable = tuple(KiCadPadGeometry(**pad) for pad in inspected["editable_pads"])
    unsupported = inspected.get("unsupported_pads", 0)
    note = (f"{unsupported} pad{'s' if unsupported != 1 else ''} require KiCad Footprint Editor."
            if unsupported else "")
    outlines = tuple(KiCadOutline(graphic["shape"], graphic["group"],
                                  tuple(map(tuple, graphic["points"])), graphic["stroke"])
                     for graphic in inspected.get("outlines", ()))
    return FootprintSource(
        path, None, tuple(inspected["pad_numbers"]), inspected["svg"], editable, inspected["digest"], note, outlines,
    )


def save_edited_footprint(
    source_path: str | Path, destination_path: str | Path, pad_edits: Iterable[KiCadPadGeometry], *,
    added_pads: Iterable[KiCadPadGeometry] = (), removed_pads: Iterable[KiCadPadGeometry] = (),
    toolchain=None, expected_digest: str | None = None,
) -> Path:
    """@brief Write a new native footprint while keeping unedited KiCad geometry intact.

    @param source_path Actual local KiCad .kicad_mod file inspected for editing.
    @param destination_path New .kicad_mod file. It must not already exist.
    @param pad_edits Complete geometry for each changed pad, including its type and shape.
    @param added_pads Complete geometry for new standard pads.
    @param removed_pads Original editable pad identities to omit from the copy.
    @param toolchain Existing local KiCad instance, if already discovered.
    @param expected_digest Optional hash to prevent edits against a changed source.
    @return The saved KiCad footprint file ready to assign to a component.
    """
    if toolchain is None:
        toolchain = installed_kicad_toolchain()
    return toolchain.save_footprint_copy(source_path, destination_path, tuple(map(asdict, pad_edits)),
                                         added_pads=tuple(map(asdict, added_pads)),
                                         removed_pads=tuple(map(asdict, removed_pads)),
                                         expected_digest=expected_digest)
