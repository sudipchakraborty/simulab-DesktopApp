"""@brief Exchange saved desktop component and footprint libraries as data-only ZIPs."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as CompressionError

from .components.library import ComponentLibrary
from .core.local_files import file_write_lock
from .footprints import load_footprint
from .footprints.kicad_library import KiCadFootprintLibrary
from .paths import resource_path
from .pcb.footprint_assignments import ComponentFootprintAssignments, encode_footprint_assignment
from .pcb.native_sync import standalone_footprint_info
from .pcb.project import FootprintBinding, footprint_binding_error


_FORMAT = "simulab-library"
_VERSION = 1
_MANIFEST = "manifest.json"
_CATALOG = "catalog/components.json"
_ASSIGNMENTS = "assignments.json"
_COMPONENT_SUFFIX = ".simulab-component.json"
_NATIVE_SUFFIX = ".simulab-footprint.json"
_FOOTPRINT_SUFFIXES = (_NATIVE_SUFFIX, ".kicad_mod")
_MAX_FILES = 8192
_MAX_BYTES = 512 * 1024 * 1024
_MAX_ENTRY_BYTES = 16 * 1024 * 1024
_SNAPSHOT = re.compile(r"[a-f0-9]{32}")
_REFERENCE = re.compile(r"([^\\/:]+):([^\\/:]+)")
_DEVICE_NAME = re.compile(r"(?:CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", re.IGNORECASE)
_UNSAVED_DIRECTORIES = {"drafts", "recovery", "recovery backups"}


@dataclass(frozen=True)
class ArchiveReport:
    """@brief Counts of component designs, footprint files, and bindings in a ZIP operation.
    @param component_kinds Component kinds newly installed in the live catalog.
    @param skipped Existing identical records reused during import.
    """

    components: int
    footprints: int
    assignments: int
    component_kinds: tuple[str, ...] = ()
    skipped: int = 0


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def _unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"Duplicate library archive field '{name}'.")
        result[name] = value
    return result


def _parse_json(raw: bytes, label: str) -> dict:
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ValueError(f"Invalid library archive {label}.") from error
    if not isinstance(value, dict):
        raise ValueError(f"Invalid library archive {label}.")
    return value


def _portable_name(name: str) -> bool:
    return (bool(name) and name.isprintable() and name == name.strip() and not name.startswith(".")
            and not name.endswith(".") and not _DEVICE_NAME.fullmatch(name.partition(".")[0].rstrip())
            and not any(char in name for char in '<>:"/\\|?*'))


def _section(name: str) -> str:
    parts = name.split("/")
    if len(name) > 1024 or any(not _portable_name(part) for part in parts):
        raise ValueError(f"Invalid library ZIP member: {name!r}.")
    if name in (_MANIFEST, _ASSIGNMENTS, _CATALOG):
        return name
    if len(parts) == 2 and parts[0] == "components" and parts[1].endswith(_COMPONENT_SUFFIX):
        return "components"
    if len(parts) == 3 and parts[:2] == ["catalog", "pcb-footprints"] and parts[2].endswith(".json"):
        return "catalog footprints"
    if len(parts) >= 2 and parts[0] == "footprints":
        if parts[1] == "kicad-libraries":
            if len(parts) > 2 and _SNAPSHOT.fullmatch(parts[2]):
                if parts[3:] == ["footprints.json"]:
                    return "KiCad index"
                if len(parts) == 5 and parts[3] == "library.pretty" and parts[4].endswith(".kicad_mod"):
                    return "footprints"
        elif (not _UNSAVED_DIRECTORIES.intersection(part.casefold() for part in parts[1:-1])
              and parts[-1].casefold().endswith(_FOOTPRINT_SUFFIXES)):
            return "footprints"
    raise ValueError(f"Unsupported library ZIP member: {name!r}.")


def _read_bounded(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_ENTRY_BYTES + 1)
    if len(raw) > _MAX_ENTRY_BYTES:
        raise ValueError(f"Library file '{path.name}' is too large for a portable ZIP.")
    return raw


def _saved_footprints(root: Path) -> dict[str, Path]:
    result = {}
    for directory, folders, files in os.walk(root):
        parent = Path(directory)
        folders[:] = [name for name in folders if _portable_name(name)
                      and name.casefold() not in _UNSAVED_DIRECTORIES
                      and (parent / name).resolve() == parent / name]
        for name in files:
            path = parent / name
            member = "footprints/" + path.relative_to(root).as_posix()
            if path.resolve() != path:
                continue
            try:
                _section(member)
            except ValueError:
                continue
            result[member] = path
    return result


def _portable_assignments(directory: Path, kinds, assets) -> dict:
    records = {}
    location = directory / "footprints"
    assignments = ComponentFootprintAssignments(directory / "footprint-assignments")
    for kind, binding in sorted(assignments.bindings(kinds).items()):
        source = binding.source
        if _REFERENCE.fullmatch(source):
            records[kind] = {"reference": source, "pins": binding.pins}
            continue
        path = Path(source).expanduser().resolve()
        if not path.name.casefold().endswith(_FOOTPRINT_SUFFIXES) or not path.is_file():
            raise ValueError(f"The assigned footprint for '{kind}' is unavailable: {path.name}.")
        member = "footprints/" + path.relative_to(location).as_posix() if path.is_relative_to(location) else ""
        if member not in assets:
            raw = _read_bounded(path)
            suffix = _NATIVE_SUFFIX if path.name.casefold().endswith(_NATIVE_SUFFIX) else ".kicad_mod"
            filename = path.name if _portable_name(path.name) else f"footprint{suffix}"
            member = f"footprints/linked/{sha256(raw).hexdigest()}/{filename}"
            assets[member] = raw
        records[kind] = {"file": member, "pins": binding.pins}
    return records


def _write_zip(path: Path, assets: dict[str, bytes | Path]) -> None:
    if len(assets) >= _MAX_FILES or len({name.casefold() for name in assets}) != len(assets):
        raise ValueError("The library has too many files or duplicate portable filenames.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".simulab-library-", suffix=".zip", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        digests = {}
        total = 0
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for name, asset in sorted(assets.items()):
                _section(name)
                raw = _read_bounded(asset) if isinstance(asset, Path) else asset
                total += len(raw)
                if len(raw) > _MAX_ENTRY_BYTES or total > _MAX_BYTES - _MAX_ENTRY_BYTES:
                    raise ValueError("The library exceeds the portable ZIP size limit.")
                archive.writestr(name, raw)
                digests[name] = sha256(raw).hexdigest()
            archive.writestr(_MANIFEST, _json_bytes({"format": _FORMAT, "version": _VERSION, "files": digests}))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def export_library_archive(path: str | Path, component_library: ComponentLibrary,
                           data_directory: str | Path) -> ArchiveReport:
    """@brief Package the bundled catalog and saved local library in a portable ZIP.
    @param path Destination ZIP selected by the user.
    @param component_library Loaded component catalog owned by the application.
    @param data_directory Profile containing saved footprint files and assignments.
    @return Archive entry counts. Installed KiCad libraries retain their standard references.
    """
    directory = Path(data_directory).expanduser().resolve()
    bundled = component_library.bundled_catalog
    component_files = component_library.portable_design_files()
    kinds = bundled.keys() | {name.removesuffix(_COMPONENT_SUFFIX) for name in component_files}
    assets = _saved_footprints(directory / "footprints")
    assignments = _portable_assignments(directory, kinds, assets)
    footprint_count = sum(_section(name) == "footprints" for name in assets)
    stock_footprints = {f"catalog/pcb-footprints/{item.name}": item
                        for item in resource_path("pcb-footprints").glob("*.json")}
    assets.update(stock_footprints)
    assets.update({f"components/{name}": raw for name, raw in component_files.items()})
    assets[_CATALOG] = _json_bytes(bundled)
    assets[_ASSIGNMENTS] = _json_bytes(assignments)
    _write_zip(Path(path).expanduser().absolute(), assets)
    return ArchiveReport(len(kinds), footprint_count + sum(name.endswith(_NATIVE_SUFFIX) for name in stock_footprints),
                         len(assignments))


def _stage_zip(path: Path, directory: Path) -> dict[str, str]:
    if path.stat().st_size > _MAX_BYTES + _MAX_ENTRY_BYTES:
        raise ValueError("The library ZIP exceeds the maximum archive size.")
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > _MAX_FILES or sum(info.file_size for info in members) > _MAX_BYTES:
                raise ValueError("The library ZIP has too many files or exceeds the maximum unpacked size.")
            sections = {}
            names = set()
            for info in members:
                name = info.orig_filename
                section = _section(name)
                file_type = stat.S_IFMT(info.external_attr >> 16)
                if (name.casefold() in names or info.is_dir() or file_type not in (0, stat.S_IFREG)
                        or info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                        or info.file_size > _MAX_ENTRY_BYTES):
                    raise ValueError(f"Duplicate, unsupported, or oversized library ZIP member: {name!r}.")
                names.add(name.casefold())
                sections[name] = section
            if not {_MANIFEST, _CATALOG, _ASSIGNMENTS} <= sections.keys():
                raise ValueError("The ZIP is missing the SimuLab library archive metadata.")
            manifest = _parse_json(archive.read(_MANIFEST), "manifest")
            files = manifest.get("files")
            if (manifest.get("format") != _FORMAT or type(manifest.get("version")) is not int
                    or manifest["version"] != _VERSION or not isinstance(files, dict)
                    or files.keys() != sections.keys() - {_MANIFEST}):
                raise ValueError("Unsupported or incomplete SimuLab library ZIP.")
            del sections[_MANIFEST]
            for name in sections:
                raw = archive.read(name)
                if sha256(raw).hexdigest() != files[name]:
                    raise ValueError(f"Library ZIP file '{name}' did not match its manifest.")
                target = directory / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            return sections
    except (BadZipFile, RuntimeError, NotImplementedError, CompressionError) as error:
        raise ValueError("Could not read the SimuLab library ZIP.") from error


def _validate_footprints(stage: Path, members: dict[str, str]) -> tuple[dict, set[Path]]:
    root = stage / "footprints" / "kicad-libraries"
    snapshots = {Path(name).parts[2] for name, section in members.items() if section == "KiCad index"}
    choices = {entry.path: entry for entry in KiCadFootprintLibrary(root).entries()}
    data = {}
    for member, section in members.items():
        path = stage / member
        if section == "footprints":
            native = member.casefold().endswith(_NATIVE_SUFFIX)
            footprint = load_footprint(path) if native else None
            pads = (tuple(pad.number for pad in footprint.pads if pad.kind != "mounting_hole")
                    if native else standalone_footprint_info(str(path))[1])
            if path.is_relative_to(root) and (path not in choices or set(pads) != set(choices[path].pads)):
                raise ValueError(f"KiCad footprint '{path.name}' does not match its library index.")
            data[member] = (footprint.component_kind if native else None, pads)
        elif section == "catalog footprints" and member.endswith(_NATIVE_SUFFIX):
            load_footprint(path)
    for snapshot in snapshots:
        location = root / snapshot
        index = _parse_json((location / "footprints.json").read_bytes(), "KiCad footprint index")
        if set(index["footprints"]) != {entry.name for entry in choices.values() if entry.path.is_relative_to(location)}:
            raise ValueError(f"KiCad footprint snapshot '{snapshot}' is incomplete.")
    return data, {root / snapshot for snapshot in snapshots}


def _assignment_files(stage: Path, directory: Path, records: dict, catalog: dict, footprints: dict):
    for kind, record in records.items():
        if (kind not in catalog or not isinstance(record, dict)
                or record.keys() not in ({"file", "pins"}, {"reference", "pins"})
                or not isinstance(record["pins"], dict) or any(not isinstance(pads, list) for pads in record["pins"].values())):
            raise ValueError(f"Invalid footprint assignment for '{kind}'.")
        pins = {pin: tuple(pads) for pin, pads in record["pins"].items()}
        if pins.keys() - {pin["id"] for pin in catalog[kind]["pins"] if pin.get("schematicOnly") is not True}:
            raise ValueError(f"The footprint assignment for '{kind}' contains an unknown pin.")
        if "file" in record:
            name = record["file"]
            if not isinstance(name, str) or name not in footprints:
                raise ValueError(f"The footprint assignment for '{kind}' references an absent library file.")
            native_kind, numbers = footprints[name]
            mapped = [pad for pads in pins.values() for pad in pads]
            if (any(not isinstance(pad, str) or pad not in numbers for pad in mapped)
                    or native_kind is not None and (native_kind != kind or len(mapped) != len(set(mapped)))):
                raise ValueError(f"The footprint assignment for '{kind}' does not match its pads.")
            source = str(directory / name)
        else:
            source = record["reference"]
            match = _REFERENCE.fullmatch(source) if isinstance(source, str) else None
            if match is None or any(not _portable_name(part) for part in match.groups()):
                raise ValueError(f"Invalid footprint reference for '{kind}'.")
        binding = FootprintBinding(source, pins)
        if (error := footprint_binding_error(binding)) is not None:
            raise ValueError(f"Invalid footprint assignment for '{kind}': {error}")
        filename, raw = encode_footprint_assignment(kind, binding)
        path = stage / "footprint-assignments" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        yield path, directory / "footprint-assignments" / filename


def _same_file(first: Path, second: Path) -> bool:
    if second.resolve() != second or not second.is_file() or first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as left, second.open("rb") as right:
        return file_digest(left, "sha256").digest() == file_digest(right, "sha256").digest()


def _same_asset(source: Path, target: Path) -> bool:
    if source.is_file():
        return _same_file(source, target)
    return target.is_dir() and all(_same_file(path, target / path.relative_to(source))
                                   for path in source.rglob("*") if path.is_file())


def _plan_install(pairs) -> tuple[list[tuple[Path, Path]], int]:
    pending = []
    skipped = 0
    for source, target in pairs:
        if target.resolve() != target:
            raise ValueError(f"Library import will not follow a redirected destination: {target.name}.")
        if not target.exists():
            pending.append((source, target))
        elif _same_asset(source, target):
            skipped += 1
        else:
            raise ValueError(f"Library import conflicts with the existing file or folder '{target.name}'.")
    return pending, skipped


def _publish_file(source: Path, target: Path) -> None:
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".simulab-import-", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        shutil.copyfile(source, temporary)
        if os.name == "nt":
            temporary.rename(target)
        else:
            os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _publication():
    created = []

    def publish(pending):
        for source, target in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.resolve() != target or target.exists():
                raise ValueError(f"The library destination changed during import: {target.name}.")
            moved = source.is_dir()
            if moved:
                source.rename(target)
            else:
                _publish_file(source, target)
            created.append((source, target, moved))

    try:
        yield publish
    except BaseException as error:
        blocked = []
        for source, target, moved in reversed(created):
            try:
                if moved:
                    target.rename(source)
                elif _same_file(source, target):
                    target.unlink()
                elif target.exists():
                    blocked.append(target.name)
            except OSError:
                blocked.append(target.name)
        if blocked:
            raise OSError(f"Library import failed. Could not roll back: {', '.join(blocked)}.") from error
        raise


def import_library_archive(path: str | Path, component_library: ComponentLibrary,
                           data_directory: str | Path) -> ArchiveReport:
    """@brief Validate and merge a portable ZIP into the current SimuLab profile.
    @param path SimuLab library ZIP selected by the user.
    @param component_library Destination catalog and component library.
    @param data_directory Profile receiving saved footprints and rebased assignments.
    @return Counts, reused entries, and newly available component IDs for UI refresh.
    Existing differing files are protected. Bundled entries come from the installed app.
    """
    directory = Path(data_directory).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    lock = file_write_lock(directory / "library.zip", namespace="library-import",
                           conflict_message="Another SimuLab window is importing a library. Try again.")
    with lock, tempfile.TemporaryDirectory(dir=directory, prefix=".library-import-") as temporary:
        stage = Path(temporary).resolve()
        members = _stage_zip(Path(path).expanduser(), stage)
        bundled = _parse_json((stage / _CATALOG).read_bytes(), "bundled component catalog")
        missing = bundled.keys() - component_library.bundled_catalog.keys()
        if missing:
            raise ValueError(f"This archive needs bundled components unavailable in this version: {', '.join(sorted(missing))}.")
        files = {Path(name).name: (stage / name).read_bytes() for name, section in members.items() if section == "components"}
        existing = component_library.portable_design_files()
        try:
            footprints, snapshots = _validate_footprints(stage, members)
            bindings = _parse_json((stage / _ASSIGNMENTS).read_bytes(), "footprint assignments")
            with _publication() as publish, component_library.portable_import(files) as definitions:
                catalog = {**component_library.catalog, **definitions}
                assignments = list(_assignment_files(stage, directory, bindings, catalog, footprints))
                destination = component_library.directory.resolve()
                pairs = [(stage / "components" / name, destination / name) for name in files]
                pairs.extend((snapshot, directory / snapshot.relative_to(stage)) for snapshot in sorted(snapshots))
                pairs.extend((stage / name, directory / name) for name in footprints
                             if not name.startswith("footprints/kicad-libraries/"))
                pending, skipped = _plan_install([*pairs, *assignments])
                publish(pending)
        except (AttributeError, KeyError, TypeError, RecursionError) as error:
            raise ValueError("The library ZIP contains invalid component or footprint data.") from error
        changed = tuple(sorted(name.removesuffix(_COMPONENT_SUFFIX) for name in files.keys() - existing.keys()))
        return ArchiveReport(len(files), len(footprints), len(bindings), changed, skipped)
