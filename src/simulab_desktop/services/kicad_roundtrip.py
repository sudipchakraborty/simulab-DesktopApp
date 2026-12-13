"""@brief Safe, local edit copies for the KiCad symbol and footprint editors."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory, mkdtemp

from ..components.design import DEFAULT_SYMBOL_OUTLINE, KiCadPinPresentation, PinAppearance
from ..components.kicad_symbol_export import encode_kicad_symbol, symbol_pin_numbers
from ..components.kicad_symbols import KiCadSymbolLibrary
from ..footprints import export_kicad_footprint


_LIBRARY = "SimuLab_Edit"
_MAX_SYMBOL = 32 * 1024 * 1024
_MAX_FOOTPRINT = 8 * 1024 * 1024


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("The saved KiCad file is empty or exceeds the import size limit.")
    return data


@dataclass(frozen=True)
class KiCadEditProject:
    """@brief Project-local library and exact editable asset created for the requested edit.
    @param project_file The KiCad project to open.
    @param item_file The file in which KiCad saves the local symbol or footprint.
    @param item_name Entry name to select in the project-local library.
    @param initial_digest Digest of the unedited asset used to detect saved changes.
    @param limit Maximum asset size supported by the importing application.
    """

    project_file: Path
    item_file: Path
    item_name: str
    initial_digest: str
    limit: int

    @property
    def directory(self) -> Path:
        """@brief Return the project root used as the editor's working directory."""
        return self.project_file.parent

    def read_changes(self) -> bytes:
        """@brief Capture one saved edit without modifying original or staged library files.
        @return Saved bytes when the KiCad editor changed the staged asset.
        """
        edited = _read(self.item_file, self.limit)
        if sha256(edited).hexdigest() == self.initial_digest:
            raise ValueError("Save the changes in the KiCad editor before importing them.")
        return edited


def _stage_project(parent: str | Path) -> Path:
    parent = Path(parent).expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(prefix="SimuLab-KiCad-", dir=parent))
    project = work / f"{_LIBRARY}.kicad_pro"
    project.write_text('{"meta":{"filename":"SimuLab_Edit.kicad_pro","version":1}}\n', encoding="utf-8")
    return project


def _library_table(project: Path, prefix: str, entry: str) -> None:
    table = (f"({prefix}_lib_table\n  (version 7)\n"
             f'  (lib (name "{_LIBRARY}") (type "KiCad") (uri "${{KIPRJMOD}}/{entry}") '
             '(options "") (descr "SimuLab edit copy"))\n)\n')
    (project.parent / f"{prefix}-lib-table").write_text(table, encoding="utf-8")


def stage_symbol_edit(parent: str | Path, design, definition: dict) -> KiCadEditProject:
    """@brief Create a single-symbol KiCad project with the current editable native appearance.
    @param parent Directory for independent project copies.
    @param design Current component draft, which may have no saved library file yet.
    @param definition Validated model and pin types for that draft.
    @return A staged project with an editable symbol-library entry.
    """
    name = "Current_Symbol"
    data = encode_kicad_symbol(design, definition, name).encode("utf-8")
    project = _stage_project(parent)
    item = project.with_suffix(".kicad_sym")
    item.write_bytes(data)
    _library_table(project, "sym", item.name)
    return KiCadEditProject(project, item, name, sha256(data).hexdigest(), _MAX_SYMBOL)


def stage_footprint_edit(parent: str | Path, *, footprint=None, source: Path | None = None,
                         source_digest: str | None = None) -> KiCadEditProject:
    """@brief Copy a real KiCad footprint or export a native SimuLab draft for external editing.
    @param parent Directory for independent project copies.
    @param footprint Optional native draft used when there is no KiCad source file.
    @param source Optional existing KiCad footprint copied byte-for-byte.
    @param source_digest Digest of the displayed source, used to reject stale geometry.
    @return A staged project with an editable footprint-library entry.
    """
    if (source is None) == (footprint is None):
        raise ValueError("Choose one native or KiCad footprint to edit.")
    if source is not None:
        source = Path(source)
        if source.suffix.lower() != ".kicad_mod":
            raise ValueError("Choose a KiCad .kicad_mod footprint to edit.")
        raw = _read(source, _MAX_FOOTPRINT)
        if source_digest is not None and source_digest != sha256(raw).hexdigest():
            raise ValueError("The original footprint changed. Reload its preview before editing it.")
    project = _stage_project(parent)
    library = project.with_suffix(".pretty")
    library.mkdir()
    name = source.stem if source is not None else "Current_Footprint"
    item = library / f"{name}.kicad_mod"
    if source is not None:
        item.write_bytes(raw)
    else:
        export_kicad_footprint(item, footprint)
        raw = _read(item, _MAX_FOOTPRINT)
    _library_table(project, "fp", library.name)
    return KiCadEditProject(project, item, name, sha256(raw).hexdigest(), _MAX_FOOTPRINT)


def launch_kicad_project(edit: KiCadEditProject, executable: str | Path, *, spawn=subprocess.Popen):
    """@brief Open the staged project in the native KiCad Manager without a shell.
    @param edit Staged project-local library to open.
    @param executable Installed KiCad Manager binary supplied by the host.
    @param spawn Injectable process starter used by the desktop host and tests.
    @return The launched editor process.
    """
    manager = Path(executable).resolve()
    if not manager.is_file():
        raise ValueError("KiCad Manager is missing beside the installed PCB Editor.")
    return spawn([str(manager), str(edit.project_file)], cwd=edit.directory)


def apply_symbol_edit(edit: KiCadEditProject, original):
    """@brief Convert KiCad's saved symbol back into a native draft while retaining stable terminals.
    @param edit Staged symbol project already saved by the KiCad Symbol Editor.
    @param original Native component draft from the moment the copy was created.
    @return A new appearance draft retaining the original model, properties and physical assignments.
    """
    data = edit.read_changes()
    with TemporaryDirectory(prefix="simulab-kicad-symbol-import-") as directory:
        snapshot = Path(directory) / edit.item_file.name
        snapshot.write_bytes(data)
        library = KiCadSymbolLibrary.load(snapshot)
        if edit.item_name not in library.names:
            raise ValueError(f"Keep the symbol named {edit.item_name} in the staged library before saving it.")
        symbol = library.symbol(edit.item_name)
        if symbol.unit_count != 1 or symbol.alternate_style:
            raise ValueError("Keep a single unit and body style in this edit copy.")
    expected = {frozenset(symbol_pin_numbers(pin)) for pin in original.pins if not pin.schematic_only}
    observed = {frozenset(pin.pad_numbers): pin for pin in symbol.pins}
    if expected != observed.keys():
        raise ValueError("Keep the original pin numbers and pin stacks when editing this component in KiCad.")

    pins = []
    for native in original.pins:
        if native.schematic_only:
            pins.append(native)
            continue
        source_numbers = symbol_pin_numbers(native)
        imported = observed[frozenset(source_numbers)]
        label = " ".join(imported.name.split())[:48] or native.label
        appearance = native.appearance
        if appearance is not None or imported.hidden:
            appearance = replace(appearance or PinAppearance(), direction=None, placed=False if imported.hidden else None)
            if not appearance.overrides():
                appearance = None
        pins.append(replace(native, label=label, side=imported.side, edge_position=None, lead_length=None,
                            drawn_position=None, appearance=appearance,
                            kicad=KiCadPinPresentation(source_numbers, imported.electrical_type,
                                                       imported.point, imported.inner_point,
                                                       imported.show_name, imported.show_number)))
    body_patch = {"shape": "none", "artwork": symbol.artwork, "body_bounds": None}
    if original.shape != "none":
        bodies = [(index, shape) for index, shape in enumerate(symbol.artwork)
                  if shape.kind == "rectangle" and shape.fill]
        if len(bodies) > 1 or any(shape.kind == "rectangle" and shape.fill for shape in original.artwork):
            bodies = [(index, shape) for index, shape in bodies
                      if shape.fill.casefold() == original.body_color.casefold()]
        if len(bodies) == 1:
            index, body = bodies[0]
            (x1, y1), (x2, y2) = body.points
            box = min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
            exported_outline = original.body_outline_color or original.outline_color or DEFAULT_SYMBOL_OUTLINE
            body_outline = original.body_outline_color if body.stroke.casefold() == exported_outline.casefold() else body.stroke
            body_patch.update(shape=original.shape, body_bounds=box, body_color=body.fill,
                              body_outline_color=body_outline, outline_width=body.width,
                              artwork=symbol.artwork[:index] + symbol.artwork[index + 1:])
    return replace(original, width=symbol.width, height=symbol.height, pins=tuple(pins), lead_length=0, **body_patch)
