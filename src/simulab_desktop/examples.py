"""@brief Discover portable teaching projects and prepare editable example copies."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import mkdtemp

from .core.documents import WorkspaceSnapshot, load_document_snapshot, parse_document
from .core.registry import ComponentRegistry
from .paths import resource_path
from .pcb.project import board_path_for, load_pcb_project


_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,89}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_FIRMWARE_BOARDS = {"uno", "nano", "mega2560", "esp32s3", "yd-n16r8"}
_AVAILABILITY = {"simulation", "hardware-required"}
_MAX_MANIFEST_BYTES = 65_536
_MAX_SOURCE_BYTES = 1_000_000


def _read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds the supported size.")
    return data


def _member(directory: Path, value: str, section: str) -> Path:
    if not isinstance(value, str) or "\\" in value or PureWindowsPath(value).drive:
        raise ValueError(f"Use a relative path under {section}.")
    pieces = value.split("/")
    if len(pieces) < 2 or pieces[0] != section or any(piece in {"", ".", ".."} for piece in pieces):
        raise ValueError(f"Use a relative path under {section}.")
    candidate = directory.joinpath(*pieces).resolve()
    if not candidate.is_relative_to(directory / section) or not candidate.is_file():
        raise ValueError(f"Example file {value} is missing or outside {section}.")
    return candidate


def _required_text(value, *, name: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or not value.isprintable():
        raise ValueError(f"Invalid example {name}.")
    return value.strip()


@dataclass(frozen=True)
class ExampleFirmware:
    """@brief Prebuilt firmware identified by its exact source set and compiler profile."""

    path: Path
    board: str
    source_digest: str

    def matches(self, document: dict) -> bool:
        """@brief Check that the learner still has the exact source and target of this build.
        @param document Current IDE workspace.
        @return Whether the verified firmware can run for this source and board.
        """
        if self.board != document["board"]:
            return False
        sources = {source["name"]: source["content"] for source in document["files"]}
        encoded = json.dumps(sources, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return sha256(encoded).hexdigest() == self.source_digest


@dataclass(frozen=True)
class ExampleProject:
    """@brief Paths and teaching metadata for one bundled simulation project."""

    identifier: str
    title: str
    workspace: Path
    category: str = ""
    availability: str = ""
    notes: str = ""
    sources: tuple[tuple[str, Path], ...] = ()
    pcb: Path | None = None
    firmware: ExampleFirmware | None = None

    def load_workspace(self, registry: ComponentRegistry) -> WorkspaceSnapshot:
        """@brief Validate the schematic and load the accompanying code into the IDE.
        @param registry Catalog for model and connection validation.
        @return Detached workspace snapshot with the sources from the teaching package.
        """
        snapshot = load_document_snapshot(self.workspace, registry)
        if not self.sources:
            return snapshot
        remaining = _MAX_SOURCE_BYTES
        files = []
        for name, source in self.sources:
            data = _read_bounded(source, remaining)
            remaining -= len(data)
            content = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            files.append({"name": name, "content": content})
        document = {**snapshot.document, "files": files, "activeFile": "sketch.ino", "breakpoints": {}}
        return snapshot._replace(document=parse_document(json.dumps(document, ensure_ascii=False), registry))

    def compiled_image(self, document: dict) -> tuple[bytes, str] | None:
        """@brief Read prebuilt firmware only for the exact documented source and board.
        @param document Validated workspace with the files to match.
        @return Firmware bytes and format, or None on a source or target mismatch.
        """
        firmware = self.firmware
        if firmware is None or not firmware.matches(document):
            return None
        image_format = "bin" if firmware.board in {"esp32s3", "yd-n16r8"} else "hex"
        limit = 16 * 1024 * 1024 if image_format == "bin" else 1_048_576
        image = _read_bounded(firmware.path, limit)
        return (image, image_format) if image else None

    def copy_pcb(self, destination: Path) -> Path | None:
        """@brief Copy PCB settings and companion files to a writable, independent project.
        @param destination Application-owned directory for learner copies.
        @return Copied PCB manifest path, if the example includes PCB settings.
        """
        if self.pcb is None:
            return None
        load_pcb_project(self.pcb)
        board = board_path_for(self.pcb)
        sources = [self.pcb]
        for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
            source = board.with_suffix(suffix)
            if source.is_file():
                if source.resolve().parent != self.pcb.parent:
                    raise ValueError(f"PCB companion {source.name} is outside the example schematic folder.")
                sources.append(source)
        destination.mkdir(parents=True, exist_ok=True)
        work = Path(mkdtemp(prefix=f"{self.identifier}-", dir=destination))
        try:
            for source in sources:
                shutil.copyfile(source, work / source.name)
        except OSError:
            for source in sources:
                (work / source.name).unlink(missing_ok=True)
            work.rmdir()
            raise
        return work / self.pcb.name


def _firmware(directory: Path, raw) -> ExampleFirmware | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"path", "board", "sourceSha256"}:
        raise ValueError("Expected a firmware file, board, and source checksum.")
    board, digest = raw["board"], raw["sourceSha256"]
    if not isinstance(board, str) or board not in _FIRMWARE_BOARDS or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise ValueError("Invalid example firmware board or source checksum.")
    path = _member(directory, raw["path"], "code")
    expected = ".bin" if board in {"esp32s3", "yd-n16r8"} else ".hex"
    if path.suffix.casefold() != expected:
        raise ValueError(f"Expected {expected} firmware for {board}.")
    return ExampleFirmware(path, board, digest)


def load_example(directory: Path) -> ExampleProject:
    """@brief Load one structured example from an explicit project directory."""
    directory = directory.resolve()
    raw = json.loads(_read_bounded(directory / "example.json", _MAX_MANIFEST_BYTES).decode("utf-8-sig"))
    if not isinstance(raw, dict) or type(raw.get("schemaVersion")) is not int or raw["schemaVersion"] != 1:
        raise ValueError("Unsupported example manifest version.")
    identifier = _required_text(raw.get("id"), name="identifier", maximum=90)
    if not _IDENTIFIER.fullmatch(identifier):
        raise ValueError("Use a lowercase example identifier with letters, numbers and hyphens.")
    workspace = _member(directory, raw.get("workspace"), "schematics")
    if workspace.suffix.casefold() not in {".json", ".sml"}:
        raise ValueError("Expected a .sml or .json schematic workspace.")
    raw_sources = raw.get("code", {})
    if not isinstance(raw_sources, dict) or len(raw_sources) > 32 or (raw_sources and "sketch.ino" not in raw_sources):
        raise ValueError("Example code must map sketch.ino and up to 31 additional IDE files.")
    pcb = None if raw.get("pcb") is None else _member(directory, raw["pcb"], "schematics")
    if pcb is not None:
        board_path_for(pcb)
    category = _required_text(raw.get("category", "Arduino"), name="category", maximum=100)
    availability = raw.get("availability", "simulation")
    notes = raw.get("notes", "")
    if not isinstance(availability, str) or availability not in _AVAILABILITY or not isinstance(notes, str) or len(notes) > 1500:
        raise ValueError("Invalid example availability or notes.")
    sources = tuple((name, _member(directory, source, "code")) for name, source in raw_sources.items())
    title = _required_text(raw.get("title"), name="title", maximum=200)
    return ExampleProject(identifier, title, workspace, category, availability, notes, sources, pcb,
                          _firmware(directory, raw.get("firmware")))


def available_examples(directory: Path | None = None) -> tuple[list[ExampleProject], list[str]]:
    """@brief List bundled workspaces and structured example packages in menu order.
    @param directory Optional directory supplying structured examples for an embedding host.
    @return Discovered projects and diagnostic messages for invalid packages.
    """
    resources = resource_path("examples")
    checkout = Path(__file__).resolve().parents[2]
    structured = directory if directory is not None else checkout / "examples"
    if directory is None and not ((checkout / "pyproject.toml").is_file() and structured.is_dir()):
        structured = resources
    projects = [ExampleProject(path.stem, path.stem.replace("-", " ").title(), path)
                for path in sorted(resources.glob("*.json"))]
    seen = {project.identifier for project in projects}
    warnings = []
    for manifest in sorted(Path(structured).glob("*/example.json")):
        try:
            parent = manifest.parent.resolve()
            if parent.parent != Path(structured).resolve() or manifest.resolve().parent != parent:
                raise ValueError("Example manifest is outside its project folder.")
            project = load_example(parent)
            if project.identifier in seen:
                raise ValueError(f"Duplicate example identifier {project.identifier!r}.")
            seen.add(project.identifier)
            projects.append(project)
        except (ValueError, OSError, RecursionError) as error:
            warnings.append(f"Example {manifest.parent.name}: {error}")
    return sorted(projects, key=lambda item: (item.category.casefold(), item.title.casefold())), warnings
