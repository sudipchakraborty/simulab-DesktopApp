"""Exercise the native editor's explorer, completion and window modes."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox

from simulab_desktop.ui.editor import CodePanel
from simulab_desktop.ui.editor_workspace import CodeEditorWindow


def test_file_explorer_preserves_open_editor_on_add_and_rename(qtbot, monkeypatch):
    ide = CodePanel()
    qtbot.addWidget(ide)
    ide.set_files([{"name": "sketch.ino", "content": "void setup() {}"}])
    ide.show()
    original = ide.editors["sketch.ino"]
    renamed = []
    ide.file_renamed.connect(lambda old, new: renamed.append((old, new)))

    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("pins.h", True))
    qtbot.mouseClick(ide.add_file_button, Qt.MouseButton.LeftButton)
    assert list(ide.editors) == ["sketch.ino", "pins.h"]
    assert ide.editors["sketch.ino"] is original
    assert ide.active_file() == "pins.h"
    header = ide.editors["pins.h"]
    header.setPlainText("#define LIGHT_PIN 13")

    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("hardware.h", True))
    qtbot.mouseClick(ide.rename_file_button, Qt.MouseButton.LeftButton)
    assert renamed == [("pins.h", "hardware.h")]
    assert ide.editors["hardware.h"] is header
    assert ide.files()[-1] == {"name": "hardware.h", "content": "#define LIGHT_PIN 13"}

    ide.explorer.setCurrentRow(0)
    assert ide.active_file() == "sketch.ino"
    assert not ide.delete_file_button.isEnabled()
    ide.explorer.setCurrentRow(1)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    qtbot.mouseClick(ide.delete_file_button, Qt.MouseButton.LeftButton)
    assert ide.files() == [{"name": "sketch.ino", "content": "void setup() {}"}]
    assert ide.editors["sketch.ino"] is original


def test_native_completion_accepts_project_symbols_and_arduino_members(qtbot):
    ide = CodePanel()
    qtbot.addWidget(ide)
    ide.resize(820, 540)
    ide.set_files([
        {"name": "sketch.ino", "content": ""},
        {"name": "hardware.h", "content": "#define MOTION_LED 12"},
    ])
    ide.show()
    ide.activateWindow()
    editor = ide.editors["sketch.ino"]
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    qtbot.keyClicks(editor, "MOT")
    qtbot.waitUntil(editor.completer.popup().isVisible)
    qtbot.keyClick(editor, Qt.Key.Key_Tab)
    assert editor.toPlainText() == "MOTION_LED"

    editor.clear()
    qtbot.keyClicks(editor, "Serial.pri")
    qtbot.waitUntil(editor.completer.popup().isVisible)
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    assert editor.toPlainText() == "Serial.print"

    editor.clear()
    qtbot.keyClicks(editor, "// mo")
    qtbot.keyClick(editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert not editor.completer.popup().isVisible()


def test_separate_code_ide_maximizes_and_emits_real_command_requests(qtbot):
    host = QMainWindow()
    qtbot.addWidget(host)
    ide = CodePanel()
    window = CodeEditorWindow(ide, host)
    host.show()
    window.show_editor()
    assert window.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    window.showMaximized()
    qtbot.waitUntil(window.isMaximized)
    assert window.isWindow() and not window.isModal()

    for button, signal in [
        (ide.build_button, ide.build_requested),
        (ide.run_button, ide.run_requested),
        (ide.stop_button, ide.stop_requested),
    ]:
        with qtbot.waitSignal(signal):
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    ide.set_build_busy(True)
    assert not ide.build_button.isEnabled()
    assert not ide.run_button.isEnabled()
    assert ide.stop_button.isEnabled()
    window.showNormal()
    assert not window.isMaximized()
