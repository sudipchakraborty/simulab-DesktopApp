"""@brief Portable SimuLab design files, kept separate from private device state."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from ..core.local_files import file_write_lock, write_atomic_bytes, write_atomic_text
from ..core.sml_format import decode_sml
from .git_transport import MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, validate_data_path


_BOARD = (".simulab-pcb.json", ".simulab-pcb-sheets.json", ".kicad_pcb")
_FOLDERS = ("Workspaces", "components", "footprints", "images", "pcb", "drafts", "3d-projects")


def design_path(key: str) -> bool:
    """@brief Allow only portable design formats in their expected directories.
    @param key Slash-separated path relative to the profile.
    @return Whether the path is eligible in either direction.
    """
    parts = key.split("/")
    if any(not part or part.startswith(".") for part in parts):
        return False
    first, name = parts[0], parts[-1].lower()
    if len(parts) == 1:
        return name.endswith((".sml", ".simulab.json"))
    if first == "Workspaces":
        return len(parts) == 2 and name.endswith(".sml")
    if first == "components":
        return ((len(parts) == 2 and name.endswith(".simulab-component.json"))
                or key == "components/recovery/symbol-draft.json")
    if first == "footprints":
        return (name.endswith((".simulab-footprint.json", ".kicad_mod"))
                or (parts[1] == "kicad-libraries" and name == "footprints.json"))
    if first == "images":
        return len(parts) == 2 and bool(re.fullmatch(r"[a-f0-9]{64}\.png", name))
    if first == "pcb":
        return name.endswith(_BOARD)
    if first == "drafts":
        return name.endswith((*_BOARD, ".simulab-footprint-draft.json")) or key == "drafts/3d-scene.zip"
    if first == "3d-projects":
        return name == "scene.simulab-3d.json" or (len(parts) >= 5 and parts[-3] == "models" and name == "model.json")
    return False


def _checked_path(root: Path, key: str) -> Path:
    validate_data_path(key)
    path = root / key
    if path.resolve() != path:
        raise ValueError(f"Sync cannot follow links for {key}.")
    return path


def _read(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Sync requires a regular file without links for {path.name}.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"{path.name} is too large for sync.")
    return raw


def validate_design(key: str, raw: bytes) -> None:
    """@brief Validate changed containers before publishing or installing them."""
    validate_data_path(key)
    if not design_path(key):
        raise ValueError("Unsupported design path.")
    if key.lower().endswith(".sml"):
        decode_sml(raw)
    elif key.lower().endswith(".json"):
        if not isinstance(json.loads(raw.decode("utf-8-sig")), dict):
            raise ValueError(f"Invalid design file {key}.")
    elif key.startswith("images/") and key != "images/" + sha256(raw).hexdigest() + ".png":
        raise ValueError("An image does not match its file name.")


class DesignFiles:
    """@brief Map managed designs and explicitly opened SML files to portable keys.
    @param root Local profile directory. External paths stay in a device-only index.
    """

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.index = self.root / ".sync" / "workspaces.json"

    def _links(self) -> dict[str, Path]:
        try:
            saved = json.loads(self.index.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        links = {}
        if not isinstance(saved, dict):
            raise ValueError("Invalid local workspace index.")
        for key, value in saved.items():
            validate_data_path(key)
            if (not key.startswith("Workspaces/") or not design_path(key) or not isinstance(value, str)
                    or not Path(value).is_absolute() or Path(value).suffix.lower() != ".sml"):
                raise ValueError("Invalid local workspace link.")
            links[key] = Path(value)
        return links

    def track(self, path: Path) -> None:
        """@brief Register one external workspace, never its surrounding directory.
        @param path Successfully opened or saved local SML file.
        """
        path = path.resolve()
        if path.suffix.lower() != ".sml":
            return
        if path.is_relative_to(self.root):
            relative = path.relative_to(self.root)
            if (design_path(relative.as_posix()) or relative.parts[0].casefold() in
                    {"sync conflicts", "sync backups", "recovery backups", ".sync", "updates", "3d-input", "compiler"}):
                return
        self.index.parent.mkdir(parents=True, exist_ok=True)
        with file_write_lock(self.index, namespace="sync-index", conflict_message="Workspace list is busy."):
            links = self._links()
            if path in links.values():
                return
            taken = {key.casefold() for key in links}
            key = "Workspaces/" + path.name
            if key.casefold() in taken or (self.root / key).exists():
                suffix = sha256(str(path).encode()).hexdigest()[:10]
                key = f"Workspaces/{path.stem}-{suffix}.sml"
            validate_data_path(key)
            links[key] = path
            write_atomic_text(self.index, json.dumps(links, default=str, indent=2))

    def path(self, key: str) -> Path:
        """@brief Resolve a portable key without trusting a remote absolute path.
        @return Destination in this profile or a previously registered SML file.
        """
        if not design_path(key):
            raise ValueError("Unsupported remote design path.")
        path = _checked_path(self.root, key)
        if key.startswith("Workspaces/"):
            external = self._links().get(key)
            if external is not None:
                if external != external.resolve() or path.exists():
                    raise ValueError(f"Local workspace link changed for {key}.")
                return external
        return path

    def unavailable(self, key: str) -> bool:
        """@return Whether a registered external file is missing from this device."""
        return key.startswith("Workspaces/") and key in self._links() and not self.path(key).is_file()

    def snapshot(self) -> dict[str, bytes]:
        """@brief Capture bounded file contents without scanning private profile folders.
        @return Stable portable names and the exact bytes used for change detection.
        """
        keys = {item.name for item in self.root.iterdir() if design_path(item.name)}
        for folder in _FOLDERS:
            directory = _checked_path(self.root, folder)
            if not directory.exists():
                continue
            for base, children, files in os.walk(directory, onerror=_scan_failure):
                children[:] = [name for name in children if not name.startswith(".")]
                for name in children:
                    if (Path(base) / name).resolve() != Path(base) / name:
                        raise ValueError("Linked folders cannot be synchronized.")
                for name in files:
                    key = (Path(base) / name).relative_to(self.root).as_posix()
                    if design_path(key):
                        keys.add(key)
        keys.update(self._links())
        result = {}
        total = 0
        for key in sorted(keys):
            raw = _read(self.path(key))
            if raw is None:
                continue
            total += len(raw)
            if len(result) >= MAX_FILES or total > MAX_TOTAL_BYTES:
                raise ValueError("The design collection exceeds the sync limit.")
            result[key] = raw
        return result

    def preserve(self, key: str, content: bytes, *, conflict: bool) -> Path:
        """@brief Preserve a prior version locally before a replacement or deletion.
        @return Recoverable path, outside the sync set.
        """
        folder = "Sync conflicts" if conflict else "Sync backups"
        digest = sha256(content).hexdigest()[:16]
        path = _checked_path(self.root, f"{folder}/{digest}/{key}")
        if _read(path) != content:
            write_atomic_bytes(path, content)
        return path

    def install(self, key: str, expected: bytes | None, remote: bytes | None, *, conflict=False) -> None:
        """@brief Apply a download only if the file still matches the compared snapshot.
        @param expected Previously read local bytes, or None for a new file.
        @param remote Downloaded design, or None for deletion.
        """
        path = self.path(key)
        if remote is not None:
            validate_design(key, remote)
        path.parent.mkdir(parents=True, exist_ok=True)

        def check():
            if self.path(key) != path or _read(path) != expected:
                raise ValueError(f"{key} changed during sync. Retry at startup.")

        namespace = "workspace" if key.lower().endswith(".sml") else "sync"
        with file_write_lock(path, namespace=namespace, conflict_message="A design is being saved."):
            check()
            if expected is not None:
                self.preserve(key, expected, conflict=conflict)
            if remote is None:
                check()
                path.unlink(missing_ok=True)
            else:
                write_atomic_bytes(path, remote, before_replace=check)


def _scan_failure(error):
    # An unreadable directory must never look like a batch of local deletions.
    raise error
