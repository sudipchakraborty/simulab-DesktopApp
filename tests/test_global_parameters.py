"""@brief Verify durable global editor settings through the native dialog."""

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QPushButton, QSpinBox)

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.center_guides import CENTER_GUIDE_SETTING, CenterGuideSettings
from simulab_desktop.ui.editor_preferences import AUTOSAVE_MINUTES_SETTING, DEFAULT_AUTOSAVE_MINUTES
from simulab_desktop.ui.main_window import MainWindow


def _show_window(qtbot, directory, *, restore):
    window = MainWindow(create_registry(), data_dir=directory, restore=restore)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    return window


def _edit_global_parameters(qtbot, window, change, *, accept):
    def controls():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, QDialog) and dialog.windowTitle() == "Global parameters"
            change(dialog)
            buttons = dialog.findChild(QDialogButtonBox)
            standard = QDialogButtonBox.StandardButton.Ok if accept else QDialogButtonBox.StandardButton.Cancel
            qtbot.mouseClick(buttons.button(standard), Qt.MouseButton.LeftButton)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()

    edit_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    settings_action = next(action for action in edit_menu.actions() if action.text() == "Global parameters…")
    QTimer.singleShot(0, controls)
    settings_action.trigger()


def test_symbol_center_guide_settings_persist_and_can_use_theme_color(qtbot, monkeypatch, tmp_path):
    def configure(dialog):
        visibility = dialog.findChild(QCheckBox, "symbolCenterGuideVisible")
        style = dialog.findChild(QComboBox, "symbolCenterGuideStyle")
        width = dialog.findChild(QDoubleSpinBox, "symbolCenterGuideWidth")
        theme_color = dialog.findChild(QPushButton, "symbolCenterGuideThemeColor")
        assert style.currentData() == "solid" and width.value() == 2.0
        assert not visibility.isChecked()
        assert not style.isEnabled() and not width.isEnabled()
        assert not theme_color.isEnabled()
        visibility.setChecked(True)
        assert style.isEnabled() and width.isEnabled()
        style.setCurrentIndex(style.findData("dashed"))
        width.setValue(3.5)
        qtbot.mouseClick(dialog.findChild(QPushButton, "symbolCenterGuideColor"), Qt.MouseButton.LeftButton)
        assert theme_color.isEnabled()

    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#466ab7"))
    original = _show_window(qtbot, tmp_path, restore=False)
    with qtbot.assertNotEmitted(original.editor_preferences.center_guides_changed):
        _edit_global_parameters(qtbot, original, configure, accept=False)
    assert original.editor_preferences.center_guides == CenterGuideSettings()

    with qtbot.waitSignal(original.editor_preferences.center_guides_changed, raising=True):
        _edit_global_parameters(qtbot, original, configure, accept=True)
    expected = CenterGuideSettings("dashed", 3.5, "#466ab7", visible=True)
    assert original.editor_preferences.center_guides == expected
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))[CENTER_GUIDE_SETTING] == expected.to_profile()
    assert original.close()

    reopened = _show_window(qtbot, tmp_path, restore=True)
    assert reopened.editor_preferences.center_guides == expected

    def restore_theme_color(dialog):
        assert dialog.findChild(QCheckBox, "symbolCenterGuideVisible").isChecked()
        color = dialog.findChild(QPushButton, "symbolCenterGuideColor")
        assert color.color == QColor("#466ab7")
        reset = dialog.findChild(QPushButton, "symbolCenterGuideThemeColor")
        qtbot.mouseClick(reset, Qt.MouseButton.LeftButton)
        assert not reset.isEnabled()

    _edit_global_parameters(qtbot, reopened, restore_theme_color, accept=True)
    assert reopened.editor_preferences.center_guides == CenterGuideSettings("dashed", 3.5, "", visible=True)

    def hide_guides(dialog):
        visibility = dialog.findChild(QCheckBox, "symbolCenterGuideVisible")
        visibility.setChecked(False)
        assert not dialog.findChild(QPushButton, "symbolCenterGuideColor").isEnabled()

    _edit_global_parameters(qtbot, reopened, hide_guides, accept=True)
    hidden = CenterGuideSettings("dashed", 3.5, "", visible=False)
    assert reopened.editor_preferences.center_guides == hidden
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))[CENTER_GUIDE_SETTING] == hidden.to_profile()


def test_autosave_interval_is_bounded_and_persists_from_global_parameters(qtbot, tmp_path):
    window = _show_window(qtbot, tmp_path, restore=False)
    assert window.editor_preferences.autosave_minutes == DEFAULT_AUTOSAVE_MINUTES

    def set_interval(dialog):
        field = dialog.findChild(QSpinBox, "autosaveIntervalMinutes")
        assert (field.minimum(), field.maximum()) == (1, 60)
        assert field.value() == DEFAULT_AUTOSAVE_MINUTES
        field.setValue(60)

    signal = window.editor_preferences.autosave_minutes_changed
    with qtbot.assertNotEmitted(signal):
        _edit_global_parameters(qtbot, window, set_interval, accept=False)
    assert window.editor_preferences.autosave_minutes == DEFAULT_AUTOSAVE_MINUTES

    with qtbot.waitSignal(signal) as changed:
        _edit_global_parameters(qtbot, window, set_interval, accept=True)
    assert changed.args == [60]
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))[AUTOSAVE_MINUTES_SETTING] == 60
    assert window.close()

    reopened = _show_window(qtbot, tmp_path, restore=True)
    assert reopened.editor_preferences.autosave_minutes == 60
