"""Check external editor project layout and the native menu handoff."""

import json

import pytest
from PySide6.QtWidgets import QFileDialog, QMenu

from simulab_desktop.core.registry import create_registry
from simulab_desktop.services.external_editor import export_editor_project, launch_editor
from simulab_desktop.ui.main_window import MainWindow


SOURCES = [
    {"name": "sketch.ino", "content": '#include "config.h"\nvoid setup() {}\nvoid loop() {}\n'},
    {"name": "config.h", "content": "// café\n#define LED 13\n"},
]


def test_arduino_copy_uses_matching_sketch_folder_and_preserves_source(tmp_path):
    project = export_editor_project(tmp_path, "arduino", SOURCES, "nano")
    assert project.open_path == project.directory / "sketch.ino"
    assert project.directory.name == project.open_path.stem
    assert project.directory.parent.parent == tmp_path
    for source in SOURCES:
        assert (project.directory / source["name"]).read_bytes() == source["content"].encode()
    assert "arduino:avr:nano:cpu=atmega328" in (project.directory / "sketch.yaml").read_text()
    assert export_editor_project(tmp_path, "arduino", SOURCES, "nano").directory != project.directory


def test_platformio_copy_has_real_board_config_and_extension_recommendation(tmp_path):
    project = export_editor_project(tmp_path, "platformio", SOURCES, "mega2560")
    assert project.open_path == project.directory
    assert (project.directory / "src" / "sketch.ino").read_bytes() == SOURCES[0]["content"].encode()
    assert (project.directory / "src" / "config.h").read_bytes() == SOURCES[1]["content"].encode()
    configuration = (project.directory / "platformio.ini").read_text()
    assert "platform = atmelavr" in configuration
    assert "board = megaatmega2560" in configuration
    assert "framework = arduino" in configuration
    extensions = json.loads((project.directory / ".vscode" / "extensions.json").read_text())
    assert extensions == {"recommendations": ["platformio.platformio-ide"]}


@pytest.mark.parametrize("bad_name", ["../other.cpp", "CON.h", "Sketch.ino", "sketch.ino:alt"])
def test_export_rejects_unsafe_or_duplicate_names_before_writing(tmp_path, bad_name):
    with pytest.raises(ValueError, match="filename"):
        export_editor_project(tmp_path, "arduino", [*SOURCES, {"name": bad_name, "content": ""}], "uno")
    assert not list(tmp_path.iterdir())


def test_launch_passes_an_absolute_program_and_project_as_separate_arguments(tmp_path):
    directory = tmp_path / "Location with spaces & punctuation"
    directory.mkdir()
    program = directory / "Code.exe"
    program.touch()
    program.chmod(0o700)
    project = export_editor_project(directory, "platformio", SOURCES, "uno")
    launches = []

    def spawn(command, **settings):
        launches.append((command, settings))

    launch_editor(program, project, spawn=spawn)
    command, settings = launches[0]
    assert command == [str(program), "--new-window", str(project.open_path)]
    assert settings["cwd"] == project.directory
    assert not settings.get("shell", False)


def test_main_menu_uses_the_current_internal_source_for_external_launch(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path / "app", restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    window.code.set_files(SOURCES)
    destination = tmp_path / "export"
    destination.mkdir()
    from simulab_desktop.ui import editor_menu

    program = tmp_path / "Arduino IDE.exe"
    launched = []
    monkeypatch.setattr(editor_menu, "find_editor", lambda _editor: program)
    monkeypatch.setattr(editor_menu, "launch_editor", lambda exe, project: launched.append((exe, project)))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(destination))
    menu = window.findChild(QMenu, "editor-menu")
    assert menu.menuAction() in window.menuBar().actions()
    internal, arduino, platformio = menu.actions()
    assert [action.text() for action in (internal, arduino, platformio)] == [
        "Internal Code Editor", "Open in Arduino IDE…", "Open in PlatformIO…",
    ]
    internal.trigger()
    assert window.code_window.isVisible()
    arduino.trigger()
    assert len(launched) == 1
    executable, project = launched[0]
    assert executable == program
    assert project.directory.parent.parent == destination
    assert project.open_path.read_bytes() == SOURCES[0]["content"].encode()
    assert window.code.files() == SOURCES
    window.dirty = False
