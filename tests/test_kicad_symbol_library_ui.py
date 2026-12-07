"""Verify the detached KiCad symbol chooser on the native Qt path."""

from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog

from simulab_desktop.components.kicad_symbols import KiCadSymbolLibrary
from simulab_desktop.ui.kicad_symbol_library import KiCadSymbolLibraryDialog


def _write_library(path):
    path.write_text('''(kicad_symbol_lib (version 20231120) (generator kicad_symbol_editor)
        (symbol "LED_Indicator"
            (property "Reference" "D" (at 0 2.54 0) (effects (font (size 1.27 1.27))))
            (property "Value" "LED_Indicator" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))
            (property "Footprint" "LED_THT:LED_D5.0mm" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
            (property "Description" "LED indicator" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
            (symbol "LED_Indicator_0_1"
                (rectangle (start -2.54 1.27) (end 2.54 -1.27) (stroke (width 0.254) (type default)) (fill (type none))))
            (symbol "LED_Indicator_1_1"
                (pin passive line (at -5.08 0 0) (length 2.54)
                    (name "A" (effects (font (size 1.27 1.27))))
                    (number "1" (effects (font (size 1.27 1.27)))))
                (pin passive line (at 5.08 0 180) (length 2.54)
                    (name "K" (effects (font (size 1.27 1.27))))
                    (number "2" (effects (font (size 1.27 1.27))))))
            (symbol "LED_Indicator_2_1"
                (pin passive line (at -5.08 0 0) (length 2.54)
                    (name "A" (effects (font (size 1.27 1.27))))
                    (number "3" (effects (font (size 1.27 1.27)))))
                (pin passive line (at 5.08 0 180) (length 2.54)
                    (name "K" (effects (font (size 1.27 1.27))))
                    (number "4" (effects (font (size 1.27 1.27)))))))
        (symbol "Z_Indicator_Alias" (extends "LED_Indicator") (on_board no)
            (property "Value" "Z_Indicator_Alias" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))))
    ''', encoding="utf-8")
    return path


def test_search_shows_real_symbol_preview_and_returns_an_asset_only_on_accept(qtbot, tmp_path):
    path = _write_library(tmp_path / "Indicators.kicad_sym")
    dialog = KiCadSymbolLibraryDialog(library_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.source.setCurrentIndex(dialog.source.findData(str(path.resolve())))
    qtbot.waitUntil(dialog.use_symbol.isEnabled)

    dialog.search.setText("missing")
    assert not dialog.use_symbol.isEnabled()
    assert dialog.selected_symbol is None
    dialog.search.setText("z_indi alias")
    assert dialog.use_symbol.isEnabled()
    assert dialog.choices.model().rowCount() == 1
    assert dialog.preview.scene().items()
    assert "LED_THT:LED_D5.0mm" in dialog.metadata.text()
    assert "Schematic only" in dialog.scope.text()
    assert dialog.selected_symbol is None

    qtbot.mouseClick(dialog.use_symbol, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_symbol.name == "Z_Indicator_Alias"
    assert not dialog.selected_symbol.on_board
    assert tuple(pin.number for pin in dialog.selected_symbol.pins) == ("1", "2")


def test_unreadable_library_clears_prior_selection_and_custom_file_can_be_retried(qtbot, tmp_path, monkeypatch):
    installed = tmp_path / "installed"
    installed.mkdir()
    stock = _write_library(installed / "Indicators.kicad_sym")
    custom = tmp_path / "Custom.kicad_sym"
    custom.write_text("(broken)", encoding="utf-8")
    dialog = KiCadSymbolLibraryDialog(library_directory=installed, initial_library=stock)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.use_symbol.isEnabled)

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(custom), ""))
    qtbot.mouseClick(dialog.browse, Qt.MouseButton.LeftButton)
    assert not dialog.use_symbol.isEnabled()
    qtbot.waitUntil(lambda: "Could not load" in dialog.status.text())
    assert dialog.choices.model().rowCount() == 0

    _write_library(custom)
    qtbot.mouseClick(dialog.browse, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.use_symbol.isEnabled)
    assert dialog.source.currentData() == str(custom.resolve())
    for _ in range(6):
        pin = next(iter(dialog.preview._symbol.pins.values()))
        qtbot.mouseMove(dialog.preview.viewport(), pos=dialog.preview.mapFromScene(pin.scenePos()))
        assert not pin.hasCursor()
        assert dialog.preview.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
        dialog.browse.click()
        qtbot.waitUntil(dialog.use_symbol.isEnabled)
    dialog.reject()
    assert dialog.selected_symbol is None


def test_previous_library_loading_in_background_cannot_replace_the_current_choice(qtbot, tmp_path):
    slow = _write_library(tmp_path / "Slow.kicad_sym")
    fast = tmp_path / "Fast.kicad_sym"
    fast.write_text(slow.read_text(encoding="utf-8").replace("Indicator", "Connector"), encoding="utf-8")
    release_slow = Event()

    def load(path):
        if path == slow:
            release_slow.wait(5)
        return KiCadSymbolLibrary.load(path)

    dialog = KiCadSymbolLibraryDialog(library_directory=tmp_path, initial_library=slow, library_loader=load)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        dialog.source.setCurrentIndex(dialog.source.findData(str(fast.resolve())))
        qtbot.waitUntil(dialog.use_symbol.isEnabled)
    finally:
        release_slow.set()
    qtbot.waitUntil(lambda: not dialog._jobs)
    assert "LED_Connector" == dialog.choices.currentIndex().data()
    dialog.use_symbol.click()
    assert dialog.selected_symbol.name == "LED_Connector"


def test_selection_keeps_the_chosen_unit_during_filtering(qtbot, tmp_path):
    library = _write_library(tmp_path / "Indicators.kicad_sym")
    dialog = KiCadSymbolLibraryDialog(library_directory=tmp_path, initial_library=library)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.use_symbol.isEnabled)
    assert dialog.unit.isVisible()

    dialog.unit.setCurrentIndex(dialog.unit.findData(2))
    dialog.search.setText("led_indic")
    assert dialog.unit.currentData() == 2
    assert dialog.use_symbol.isEnabled()
    dialog.use_symbol.click()
    assert tuple(pin.number for pin in dialog.selected_symbol.pins) == ("3", "4")


def test_can_choose_a_supported_unit_when_first_unit_has_invalid_geometry(qtbot, tmp_path):
    library = _write_library(tmp_path / "Indicators.kicad_sym")
    contents = library.read_text(encoding="utf-8").replace("at 5.08 0 180", "at 5.08 0 45", 1)
    library.write_text(contents, encoding="utf-8")
    dialog = KiCadSymbolLibraryDialog(library_directory=tmp_path, initial_library=library)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: bool(dialog.metadata.text()))
    assert not dialog.use_symbol.isEnabled()
    assert dialog.unit.isVisible()

    dialog.unit.setCurrentIndex(dialog.unit.findData(2))
    assert dialog.use_symbol.isEnabled()
    dialog.use_symbol.click()
    assert tuple(pin.number for pin in dialog.selected_symbol.pins) == ("3", "4")
