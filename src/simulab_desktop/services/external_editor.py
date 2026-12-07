"""@brief Export and open a source snapshot in a standalone development tool."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from tempfile import mkdtemp
from typing import Literal, Mapping, Sequence


EditorKind = Literal["arduino", "platformio"]
EDITOR_LABELS: Mapping[EditorKind, str] = {"arduino": "Arduino IDE", "platformio": "PlatformIO"}
_EDITOR_ENV: Mapping[EditorKind, str] = {"arduino": "SIMULAB_ARDUINO_IDE", "platformio": "SIMULAB_PLATFORMIO_EDITOR"}
_SOURCE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\.(ino|h|hpp|cpp|c)")
_RESERVED_NAME = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)\.", re.IGNORECASE)


@dataclass(frozen=True)
class _BoardExport:
    fqbn: str
    platform: str
    board: str
    options: tuple[str, ...] = ()


_S3_OPTIONS = ("board_build.partitions = default.csv",)
_BOARDS = {
    "uno": _BoardExport("arduino:avr:uno", "atmelavr", "uno"),
    "nano": _BoardExport("arduino:avr:nano:cpu=atmega328", "atmelavr", "nanoatmega328new"),
    "mega2560": _BoardExport("arduino:avr:mega:cpu=atmega2560", "atmelavr", "megaatmega2560"),
    "esp32": _BoardExport("esp32:esp32:esp32", "espressif32", "esp32dev"),
    "esp32s3": _BoardExport("esp32:esp32:esp32s3", "espressif32", "esp32-s3-devkitc-1", (
        *_S3_OPTIONS, "board_upload.flash_size = 4MB", "board_upload.maximum_size = 4194304",
    )),
    "yd-n16r8": _BoardExport("esp32:esp32:esp32s3:FlashSize=16M,PSRAM=opi", "espressif32", "esp32-s3-devkitc-1", (
        *_S3_OPTIONS, "board_upload.flash_size = 16MB", "board_upload.maximum_size = 16777216",
        "board_build.arduino.memory_type = qio_opi", "build_flags = -DBOARD_HAS_PSRAM",
    )),
}


@dataclass(frozen=True)
class ExternalEditorProject:
    """@brief The exported project directory and editor-specific opening target."""

    kind: EditorKind
    directory: Path
    open_path: Path


def _source_bytes(files: Sequence[Mapping[str, str]]) -> dict[str, bytes]:
    if not 1 <= len(files) <= 32:
        raise ValueError("Expected 1 to 32 source files.")
    sources, names, total = {}, set(), 0
    for file in files:
        name, content = file.get("name"), file.get("content")
        if (not isinstance(name, str) or not _SOURCE_NAME.fullmatch(name)
                or _RESERVED_NAME.match(name) or name.casefold() in names):
            raise ValueError("Invalid or duplicate source filename.")
        if not isinstance(content, str):
            raise ValueError("Source content must be text.")
        data = content.encode("utf-8")
        total += len(data)
        key = name.casefold()
        sources["sketch.ino" if key == "sketch.ino" else name] = data
        names.add(key)
    if "sketch.ino" not in sources or total > 1_000_000:
        raise ValueError("A source project needs sketch.ino and can contain at most 1 MB of source.")
    return sources


def export_editor_project(
    parent: str | Path, editor: EditorKind, files: Sequence[Mapping[str, str]], board: str,
) -> ExternalEditorProject:
    """@brief Create a unique local project copy in an existing directory.
    @param parent User-selected directory that will contain the new project.
    @param editor Choose the Arduino sketch or PlatformIO project format.
    @param files Portable Arduino source filenames and text.
    @param board Current SimuLab compiler profile.
    @return Exported project and the path to pass to its editor.
    """
    if editor not in EDITOR_LABELS or board not in _BOARDS:
        raise ValueError("Unsupported external editor or board profile.")
    sources = _source_bytes(files)
    profile = _BOARDS[board]
    parent = Path(parent).resolve(strict=True)
    prefix = "SimuLab-Arduino-" if editor == "arduino" else "SimuLab-PlatformIO-"
    root = Path(mkdtemp(prefix=prefix, dir=parent))
    try:
        if editor == "arduino":
            source_directory = root / "sketch"
            project = ExternalEditorProject(editor, source_directory, source_directory / "sketch.ino")
            source_directory.mkdir()
            (source_directory / "sketch.yaml").write_text(f"default_fqbn: {profile.fqbn}\n", encoding="utf-8")
        else:
            source_directory = root / "src"
            source_directory.mkdir()
            project = ExternalEditorProject(editor, root, root)
            configuration = [f"[env:{board}]", f"platform = {profile.platform}", f"board = {profile.board}",
                             "framework = arduino", *profile.options, ""]
            (root / "platformio.ini").write_text("\n".join(configuration), encoding="utf-8")
            (root / ".vscode").mkdir()
            extensions = {"recommendations": ["platformio.platformio-ide"]}
            (root / ".vscode" / "extensions.json").write_text(json.dumps(extensions, indent=2) + "\n", encoding="utf-8")
        for name, data in sources.items():
            (source_directory / name).write_bytes(data)
    except OSError:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return project


def _usable_program(path: Path) -> bool:
    if not path.is_absolute() or not path.is_file():
        return False
    return path.suffix.casefold() == ".exe" if os.name == "nt" else os.access(path, os.X_OK)


def find_editor(editor: EditorKind) -> Path | None:
    """@brief Discover the installed native editor from trusted host configuration.
    @param editor External editor to locate.
    @return Absolute executable path, or None so the user can select it.
    """
    override = os.environ.get(_EDITOR_ENV[editor])
    candidates = [Path(override).expanduser()] if override else []
    if os.name == "nt":
        paths = ("Arduino IDE/Arduino IDE.exe", "Arduino IDE/arduino-ide.exe", "Arduino/arduino.exe")
        if editor == "platformio":
            paths = ("Microsoft VS Code/Code.exe",)
        for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                candidates.extend(Path(base) / relative for relative in paths)
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.extend(Path(local) / "Programs" / relative for relative in paths)
    else:
        if sys.platform == "darwin":
            bundle = ("Arduino IDE.app/Contents/MacOS/Arduino IDE" if editor == "arduino"
                      else "Visual Studio Code.app/Contents/Resources/app/bin/code")
            candidates.append(Path("/Applications") / bundle)
        commands = ("arduino-ide", "arduino") if editor == "arduino" else ("code",)
        for command in commands:
            located = shutil.which(command)
            if located:
                candidates.append(Path(located))
    return next((path.resolve() for path in candidates if _usable_program(path)), None)


def launch_editor(executable: str | Path, project: ExternalEditorProject, *, spawn=subprocess.Popen):
    """@brief Launch a native editor with fixed arguments and no command shell.
    @param executable Installed application selected by the host or the user.
    @param project New source copy to open in the corresponding external editor.
    @param spawn Process factory that may be supplied by an embedding host.
    @return The started application process.
    """
    program = Path(executable).expanduser()
    if not _usable_program(program):
        raise ValueError(f"Select the {EDITOR_LABELS[project.kind]} application executable.")
    command = [str(program)]
    if project.kind == "platformio":
        command.append("--new-window")
    command.append(str(project.open_path))
    return spawn(command, cwd=project.directory, stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
