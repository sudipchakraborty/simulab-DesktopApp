"""@brief Track local schematic-to-PCB links and identify previously managed boards."""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path

from ..core.local_files import write_atomic_text
from .project import board_path_for


_MANIFEST_SUFFIX = ".simulab-pcb.json"
_BOARD_SUFFIX = ".kicad_pcb"


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path.expanduser().resolve()))


@dataclass(frozen=True)
class SimulationPcbLink:
    """@brief A linked board or an explicitly detached schematic copy."""

    manifest: Path | None


class SimulationPcbLinks:
    """@brief Store one local PCB link per canonical schematic path.
    @param directory Local directory receiving one atomic link record per schematic.
    """

    def __init__(self, directory: Path):
        self._directory = Path(directory)

    def _record_path(self, schematic_path: Path) -> Path:
        key = sha256(os.fsencode(_path_key(schematic_path))).hexdigest()
        return self._directory / f"{key}.json"

    def get(self, schematic_path: Path, *, revision: str | None = None) -> SimulationPcbLink | None:
        """@brief Read the PCB association for a schematic or recovery snapshot.
        @param schematic_path Source workspace file path.
        @param revision Optional content revision for a reusable recovery file path.
        @return Association or explicit detachment, or None if the record or revision is absent.
        """
        record = self._record_path(schematic_path)
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (UnicodeError, ValueError) as error:
            raise ValueError("The saved PCB link is unreadable.") from error
        if (not isinstance(data, dict) or data.keys() != {"manifest", "revision"}
                or (data["manifest"] is not None and not isinstance(data["manifest"], str))
                or (data["revision"] is not None and not isinstance(data["revision"], str))):
            raise ValueError("The saved PCB link is invalid.")
        if data["revision"] != revision:
            return None
        if data["manifest"] is None:
            return SimulationPcbLink(None)
        manifest = Path(data["manifest"])
        if not manifest.is_absolute():
            raise ValueError("The saved PCB link does not contain an absolute path.")
        board_path_for(manifest)
        return SimulationPcbLink(manifest)

    def record(self, schematic_path: Path, manifest: Path | None, *, revision: str | None = None) -> None:
        """@brief Atomically record a schematic-to-PCB handoff or a detached copy.
        @param schematic_path Source workspace file path.
        @param manifest PCB project manifest, or None to disable inherited board discovery.
        @param revision Optional content revision for a reusable recovery file path.
        """
        if manifest is not None:
            manifest = manifest.expanduser().resolve()
            board_path_for(manifest)
        contents = json.dumps({"manifest": str(manifest) if manifest is not None else None,
                               "revision": revision}, ensure_ascii=True) + "\n"
        write_atomic_text(self._record_path(schematic_path), contents)

    def forget(self, schematic_path: Path) -> None:
        """@brief Clear the association for a reusable recovery path."""
        self._record_path(schematic_path).unlink(missing_ok=True)


def find_existing_pcb(directory: Path, ids: Collection[str], board_info: Callable[[Path], Mapping], *,
                      opened: Path | None = None) -> Path | None:
    """@brief Find a previously managed PCB using stable simulation component IDs.
    @param directory Local PCB project directory scanned for manifest and board pairs.
    @param ids Component IDs in the active schematic.
    @param board_info Callable reading the persisted managed IDs from a native board.
    @param opened Explicitly opened PCB board or manifest. A matching open board resolves ambiguity.
    @return PCB manifest path, standalone opened board path, or None when no IDs overlap.
    """
    component_ids = set(ids)
    if not component_ids:
        return None

    opened_key = None
    if opened is not None:
        opened = opened.expanduser().absolute()
        if opened.name.casefold().endswith(_MANIFEST_SUFFIX):
            board, manifest = board_path_for(opened), opened
        elif opened.suffix.casefold() == _BOARD_SUFFIX:
            board, manifest = opened, opened.with_suffix(_MANIFEST_SUFFIX)
        else:
            raise ValueError("Open a SimuLab PCB project or KiCad board before updating it.")
        if component_ids.intersection(board_info(board).get("managed_ids", ())):
            return manifest if manifest.is_file() and not manifest.is_symlink() else board
        opened_key = _path_key(board)

    try:
        manifests = list(directory.iterdir())
    except FileNotFoundError:
        return None
    match = None
    for manifest in manifests:
        if (not manifest.name.casefold().endswith(_MANIFEST_SUFFIX)
                or not manifest.is_file() or manifest.is_symlink()):
            continue
        try:
            board = board_path_for(manifest)
            if not board.is_file() or board.is_symlink() or _path_key(board) == opened_key:
                continue
            overlaps = component_ids.intersection(board_info(board).get("managed_ids", ()))
        except (OSError, ValueError):
            # Files discovered in the profile have not been opened or selected by the user.
            continue
        if overlaps:
            if match is not None:
                raise ValueError("Several PCB projects match this schematic. Open the intended PCB in the PCB window "
                                 "and try Update PCB again.")
            match = manifest
    return match
