"""@brief Verify durable global editor settings through the native dialog."""

import json

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QPushButton)

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.center_guides import CENTER_GUIDE_SETTING, CenterGuideSettings
from simulab_desktop.ui.editor_preferences import (AUTOSAVE_MINUTES_SETTING, AUTOSAVE_SECONDS_SETTING,
                                                   DEFAULT_AUTOSAVE_MINUTES)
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


@pytest.mark.parametrize("seconds", (10, 30, 60, 3600))
def test_autosave_interval_is_bounded_and_persists_from_global_parameters(qtbot, tmp_path, seconds):
    window = _show_window(qtbot, tmp_path, restore=False)
    assert window.editor_preferences.autosave_minutes == DEFAULT_AUTOSAVE_MINUTES

    def set_interval(dialog):
        field = dialog.findChild(QComboBox, "autosaveIntervalSeconds")
        assert [field.itemData(i) for i in range(field.count())] == [10, 30, *range(60, 3601, 60)]
        assert field.currentData() == DEFAULT_AUTOSAVE_MINUTES * 60
        field.setCurrentIndex(field.findData(seconds))

    signal = window.editor_preferences.autosave_seconds_changed
    with qtbot.assertNotEmitted(signal):
        _edit_global_parameters(qtbot, window, set_interval, accept=False)
    assert window.periodic_save_timer.interval() == DEFAULT_AUTOSAVE_MINUTES * 60_000

    with qtbot.waitSignal(signal) as changed:
        _edit_global_parameters(qtbot, window, set_interval, accept=True)
    assert changed.args == [seconds]
    assert window.periodic_save_timer.isActive() and window.periodic_save_timer.interval() == seconds * 1000
    stored = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert stored[AUTOSAVE_SECONDS_SETTING] == seconds
    assert stored[AUTOSAVE_MINUTES_SETTING] == max(1, seconds // 60)
    assert window.close()

    reopened = _show_window(qtbot, tmp_path, restore=True)
    assert reopened.editor_preferences.autosave_seconds == seconds
    assert reopened.periodic_save_timer.interval() == seconds * 1000


def test_legacy_autosave_interval_survives_reopening_and_upgrading_settings(qtbot, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({AUTOSAVE_MINUTES_SETTING: 17}), encoding="utf-8")
    window = _show_window(qtbot, tmp_path, restore=True)
    assert window.periodic_save_timer.interval() == 17 * 60_000

    def check_interval(dialog):
        assert dialog.findChild(QComboBox, "autosaveIntervalSeconds").currentData() == 17 * 60

    _edit_global_parameters(qtbot, window, check_interval, accept=True)
    assert json.loads(settings.read_text(encoding="utf-8"))[AUTOSAVE_SECONDS_SETTING] == 17 * 60
