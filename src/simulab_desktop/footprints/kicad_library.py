"""@brief Import and list managed, byte-preserving native KiCad footprints."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile


_SUFFIX = ".kicad_mod"
_SNAPSHOT_NAME = re.compile(r"[a-f0-9]{32}")
_MAX_FOOTPRINTS = 4096
_MAX_FOOTPRINT_BYTES = 8 * 1024 * 1024
_MAX_LIBRARY_BYTES = 128 * 1024 * 1024
_MAX_INDEX_BYTES = 16 * 1024 * 1024

FootprintInspector = Callable[[Path, tuple[str, ...]], Mapping[str, tuple[str, ...]]]


@dataclass(frozen=True)
class ImportedFootprint:
    """@brief A native KiCad footprint copy and its available electrical pad numbers.

    @param library Display name of the imported library.
    @param name Footprint filename stem used by KiCad.
    @param path Managed copy suitable for a PCB footprint binding.
    @param pads Distinct, nonempty electrical pad numbers verified by KiCad.
    """

    library: str
    name: str
    path: Path
    pads: tuple[str, ...]

    @property
    def copy_id(self) -> str:
        """@brief Return a short ID to distinguish multiple versions in a chooser."""
        return self.path.parents[1].name[:8]


def _valid_name(name: object) -> bool:
    return (isinstance(name, str) and bool(name) and name.isprintable() and name == name.strip()
            and name not in (".", "..") and not any(char in name for char in '<>:"/\\|?*'))


def _read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError(f"{path.name} exceeds the KiCad library import size limit.")
    return content


def _candidates(source: Path) -> tuple[str, list[Path]]:
    if source.is_dir() and source.suffix.casefold() == ".pretty":
        library = source.stem
        paths = []
        for child in source.iterdir():
            if child.suffix.casefold() == _SUFFIX and child.is_file():
                paths.append(child)
                if len(paths) > _MAX_FOOTPRINTS:
                    raise ValueError("This KiCad library contains too many footprint files.")
    elif source.is_file() and source.suffix.casefold() == _SUFFIX:
        library = source.parent.stem if source.parent.suffix.casefold() == ".pretty" else "Individual footprints"
        paths = [source]
    else:
        raise ValueError("Choose a KiCad .pretty folder or a .kicad_mod footprint file.")
    if not paths:
        raise ValueError(f"{source.name} contains no .kicad_mod files.")
    if not _valid_name(library) or any(not _valid_name(path.stem) for path in paths):
        raise ValueError("The KiCad library contains an unsupported footprint or library name.")
    if len({path.stem.casefold() for path in paths}) != len(paths):
        raise ValueError("The KiCad library contains duplicate footprint names.")
    return library, sorted(paths, key=lambda path: path.stem.casefold())


def _snapshot_entries(snapshot: Path) -> tuple[ImportedFootprint, ...]:
    data = _read_bounded(snapshot / "footprints.json", _MAX_INDEX_BYTES)
    try:
        index = json.loads(data)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ValueError("The imported KiCad footprint index is invalid.") from error
    if not isinstance(index, dict) or index.get("version") != 1 or not _valid_name(index.get("library")):
        raise ValueError("The imported KiCad footprint index is invalid.")
    entries = index.get("footprints")
    if not isinstance(entries, dict) or not entries or len(entries) > _MAX_FOOTPRINTS:
        raise ValueError("The imported KiCad footprint index is invalid.")
    result = []
    for name, pads in entries.items():
        if (not _valid_name(name) or not isinstance(pads, list)
                or any(not isinstance(pad, str) or not pad for pad in pads)):
            raise ValueError("The imported KiCad footprint index is invalid.")
        path = snapshot / "library.pretty" / f"{name}{_SUFFIX}"
        if path.is_file():
            result.append(ImportedFootprint(index["library"], name, path, tuple(pads)))
    return tuple(result)


class KiCadFootprintLibrary:
    """@brief Maintain immutable KiCad footprint snapshots under an injected local directory.

    @param directory Application-owned folder for managed copies and metadata.
    """

    def __init__(self, directory: str | Path):
        self.directory = Path(directory).expanduser().absolute()

    def entries(self) -> tuple[ImportedFootprint, ...]:
        """@brief List imported footprints, in library and footprint name order.

        @return Stable PCB choices from published snapshots.
        """
        if not self.directory.exists():
            return ()
        entries = [entry for snapshot in self.directory.iterdir()
                   if _SNAPSHOT_NAME.fullmatch(snapshot.name) and snapshot.is_dir()
                   for entry in _snapshot_entries(snapshot)]
        return tuple(sorted(entries, key=lambda entry: (entry.library.casefold(), entry.name.casefold(), entry.path)))

    def import_path(self, selection: str | Path, inspect: FootprintInspector) -> tuple[ImportedFootprint, ...]:
        """@brief Copy a native KiCad footprint or .pretty library after validating it.

        @param selection Local .pretty folder or .kicad_mod file selected by the user.
        @param inspect KiCad validator accepting the staged folder and ordered footprint names.
        @return Imported choices. A repeated identical import reuses the existing snapshot.
        @details Copies keep the exact KiCad geometry and can be used after the original is moved.
        Existing bindings keep their snapshots if the source files change and are imported again.
        """
        name, paths = _candidates(Path(selection).expanduser())
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".import-", dir=self.directory) as temporary:
            staged = Path(temporary) / "snapshot"
            library = staged / "library.pretty"
            library.mkdir(parents=True)
            names = tuple(path.stem for path in paths)
            digest = sha256(json.dumps((name, names), ensure_ascii=False).encode("utf-8"))
            total = 0
            for source in paths:
                content = _read_bounded(source, _MAX_FOOTPRINT_BYTES)
                total += len(content)
                if total > _MAX_LIBRARY_BYTES:
                    raise ValueError("The KiCad library exceeds the total import size limit.")
                digest.update(sha256(content).digest())
                (library / f"{source.stem}{_SUFFIX}").write_bytes(content)
            destination = self.directory / digest.hexdigest()[:32]
            if destination.is_dir():
                return _snapshot_entries(destination)
            pads = inspect(library, names)
            if set(pads) != set(names):
                raise ValueError("KiCad returned an incomplete footprint list.")
            metadata = {"version": 1, "library": name, "footprints": {item: list(pads[item]) for item in names}}
            index = staged / "footprints.json"
            index.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            _snapshot_entries(staged)
            try:
                staged.rename(destination)
            except OSError:
                if not destination.is_dir():
                    raise
            return _snapshot_entries(destination)
