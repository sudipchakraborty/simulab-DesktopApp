"""@brief Persist independent native PCB sheets in a sidecar beside their root board."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import os
import re
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from ..core.local_files import write_atomic_text
from .native_sync import sync_board
from .project import PcbProject, load_pcb_project, pcb_project_write, save_pcb_project
from .title_block import PcbTitleBlock, edit_title_block, read_pcb_title, title_block_request


_INDEX_SUFFIX = ".simulab-pcb-sheets.json"
_FILE_SUFFIX = ".kicad_pcb"
_MAX_SHEETS = 100
_MAX_INDEX_BYTES = 200_000
_CHILD_STEM = re.compile(r"^(.+)\.sheet-([a-f0-9]{32})$")


@dataclass(frozen=True)
class PcbSheet:
    """@brief An independently editable board in a named PCB sheet collection."""

    id: str
    name: str
    path: Path


@dataclass(frozen=True)
class PcbSheetCollection:
    """@brief Root board and ordered project sheets at one sidecar revision."""

    root_board: Path
    sheets: tuple[PcbSheet, ...]
    revision: str | None = None


def create_empty_pcb(path: str | Path, title_block: PcbTitleBlock, *, width: float = 100, height: float = 80) -> Path:
    """@brief Create a new closed-outline PCB and matching local settings from dimensions in mm.

    @param path Target .kicad_pcb path. Existing files are protected from replacement.
    @param title_block Optional drawing fields, with the filename as the project-name fallback.
    @param width Initial rectangular outline width in mm.
    @param height Initial rectangular outline height in mm.
    @return Absolute path to the new, editable board.
    """
    board = Path(path).expanduser().absolute()
    if board.suffix.lower() != _FILE_SUFFIX:
        raise ValueError("Choose a .kicad_pcb filename for the new PCB.")
    if any(type(value) not in (int, float) or not 1 <= value <= 2000 for value in (width, height)):
        raise ValueError("Enter board dimensions from 1 to 2000 mm.")
    settings = board.with_suffix(".simulab-pcb.json")
    _assert_new_paths(board, settings)
    with pcb_project_write(board, None):
        _assert_new_paths(board, settings)
        document, _ = sync_board(None, {"parts": [], "width": width, "height": height})
        edit_title_block(document, title_block_request(title_block))
        name = read_pcb_title(document).title or board.stem
        with TemporaryDirectory(prefix=".simulab-pcb-sheet-", dir=board.parent) as folder:
            temporary = Path(folder)
            staged_board, staged_settings = temporary / board.name, temporary / settings.name
            staged_board.write_bytes(document.dump().encode("utf-8"))
            save_pcb_project(staged_settings, PcbProject(name, width, height))
            _publish_new(staged_board, board)
            try:
                _publish_new(staged_settings, settings)
            except OSError:
                board.unlink(missing_ok=True)
                raise
    return board


def _assert_new_paths(*paths):
    if any(path.exists() or path.is_symlink() for path in paths):
        raise ValueError("A PCB or project settings file already exists at this location.")


def _publish_new(staged, target):
    if os.name == "nt":
        # Windows rename refuses an existing destination and also works on filesystems without links.
        staged.rename(target)
    else:
        os.link(staged, target)


def load_pcb_sheets(path: str | Path) -> PcbSheetCollection:
    """@brief Load the collection containing a root board or a member opened directly.

    An ordinary board without a sidecar becomes a one-sheet collection without writing anything.
    """
    board = Path(path).expanduser().resolve()
    if not board.is_file() or board.suffix.lower() != _FILE_SUFFIX:
        raise ValueError("Open a native PCB file to use board sheets.")
    child = _CHILD_STEM.fullmatch(board.stem)
    if child:
        root = board.with_name(child[1] + _FILE_SUFFIX)
        if root.is_file() and root.with_suffix(_INDEX_SUFFIX).is_file():
            collection = _read_index(root)
            if any(row.path == board for row in collection.sheets):
                return collection
    if board.with_suffix(_INDEX_SUFFIX).is_file():
        return _read_index(board)
    name = " ".join(read_pcb_title(board).title.split())
    settings = board.with_suffix(".simulab-pcb.json")
    if not name and settings.is_file():
        name = load_pcb_project(settings).name
    identity = str(uuid5(NAMESPACE_URL, f"simulab:pcb-root/{board.name}"))
    return PcbSheetCollection(board, (PcbSheet(identity, (name or board.stem)[:200], board),))


def add_pcb_sheet(collection: PcbSheetCollection, title_block: PcbTitleBlock, *,
                  width: float = 100, height: float = 80) -> PcbSheetCollection:
    """@brief Append a new independent PCB sheet, guarding the loaded sidecar revision."""
    name = title_block.title.strip()
    if not name:
        raise ValueError("Enter a title for the new PCB sheet.")
    if len(collection.sheets) >= _MAX_SHEETS:
        raise ValueError(f"A PCB collection can contain up to {_MAX_SHEETS} sheets.")
    root = collection.root_board
    index = root.with_suffix(_INDEX_SUFFIX)
    with pcb_project_write(index, collection.revision):
        identity = uuid4()
        board = _child_path(root, identity)
        create_empty_pcb(board, title_block, width=width, height=height)
        sheets = (*collection.sheets, PcbSheet(str(identity), name, board))
        data = {"schemaVersion": 1, "root": root.name,
                "sheets": [{"id": sheet.id, "name": sheet.name, "board": sheet.path.name} for sheet in sheets]}
        contents = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        try:
            write_atomic_text(index, contents)
        except OSError:
            board.unlink(missing_ok=True)
            board.with_suffix(".simulab-pcb.json").unlink(missing_ok=True)
            raise
    return PcbSheetCollection(root, sheets, sha256(contents.encode("utf-8")).hexdigest())


def _child_path(root: Path, identity: UUID) -> Path:
    return root.with_name(f"{root.stem}.sheet-{identity.hex}{_FILE_SUFFIX}")


def _read_index(root: Path) -> PcbSheetCollection:
    path = root.with_suffix(_INDEX_SUFFIX)
    with path.open("rb") as stream:
        raw = stream.read(_MAX_INDEX_BYTES + 1)
    if len(raw) > _MAX_INDEX_BYTES:
        raise ValueError("PCB sheet index exceeds its file size limit.")
    try:
        data = json.loads(raw)
        rows = data["sheets"]
        if (type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1 or data["root"] != root.name
                or not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_SHEETS):
            raise ValueError
        sheets = []
        seen = set()
        for index, row in enumerate(rows):
            identity = UUID(row["id"])
            board = _child_path(root, identity) if index else root
            name = row["name"]
            if (row["board"] != board.name or identity in seen or not isinstance(name, str)
                    or not name.isprintable() or not name.strip() or len(name) > 200):
                raise ValueError
            seen.add(identity)
            sheets.append(PcbSheet(str(identity), name, board))
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as error:
        raise ValueError(f"Invalid PCB sheet index: {path.name}") from error
    return PcbSheetCollection(root, tuple(sheets), sha256(raw).hexdigest())
