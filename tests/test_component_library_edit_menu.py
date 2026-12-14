"""@brief Verify the native Components row shortcuts and assignment persistence."""

from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest
from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QMenu,
                               QMessageBox, QPushButton, QTableWidget, QToolButton)

from simulab_desktop.components import SymbolPrimitive
from simulab_desktop.core.capacitors import CAPACITOR_VARIANT_KINDS
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import Footprint, Pad, load_footprint, save_footprint
from simulab_desktop.footprints.files import FOOTPRINT_DRAFT_SUFFIX, load_footprint_draft
from simulab_desktop.footprints.geometry import load_footprint_source
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan
from simulab_desktop.ui.component_symbol_view import ComponentSymbolView
from simulab_desktop.ui.footprint_edit_dialogs import FootprintMappingDialog
from simulab_desktop.ui.footprint_editor import FootprintEditorPanel
from simulab_desktop.ui.footprint_preview import FootprintPreview
from simulab_desktop.ui.kicad_pad_editor import KiCadPadEditor
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


def _main_window(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)

    def clean_close(owner):
        owner.dirty = False
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            for dialog in owner.findChildren(QDialog, "footprintDrawingDialog"):
                if dialog.isVisible():
                    dialog.close()
        if owner._component_workspace is not None:
            pane = owner._component_workspace.footprint_pane
            qtbot.waitUntil(lambda: not pane._tasks, timeout=40000)
            owner._component_workspace.hide()

    qtbot.addWidget(window, before_close_func=clean_close)
    window.show()
    return window


def _menu(window, kind):
    window.library.search.setText(kind)
    tree = window.library.tree
    row = window.library._rows[kind]
    tree.scrollToItem(row)
    position = tree.visualItemRect(row).center()
    viewport = tree.viewport()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, viewport.mapToGlobal(position))
    QApplication.sendEvent(viewport, event)
    menus = [menu for menu in tree.findChildren(QMenu, "componentLibraryEditMenu") if menu.isVisible()]
    menu, = menus
    return menu


def _open_action(menu, text):
    action = next(action for action in menu.actions() if action.text() == text)
    assert action.isEnabled()
    menu.hide()
    action.trigger()


def _save_package(tmp_path, name, pads):
    path = tmp_path / f"{name}.simulab-footprint.json"
    save_footprint(path, Footprint(name, "led", pads), ("A", "K"))
    return path


def _open_footprint(window):
    _open_action(_menu(window, "led"), "Edit Footprint")
    dialog, = (dialog for dialog in window.findChildren(QDialog, "footprintDrawingDialog") if dialog.isVisible())
    return dialog


@pytest.mark.parametrize("kind", ["led", "resistor-rectangle", "capacitor-electrolytic"])
def test_edit_symbol_shortcut_opens_the_clicked_drawing_and_refreshes_the_canvas(qtbot, tmp_path, kind):
    window = _main_window(qtbot, tmp_path)
    window.place_component(kind, 100, 120)
    menu = _menu(window, kind)
    assert [action.text() for action in menu.actions()] == ["Edit Symbol", "Edit Footprint", "Edit Mapping"]
    results = []

    def draw_and_save():
        dialog = window.findChild(SymbolDrawingDialog, "symbolDrawingDialog")
        if dialog is None:
            return
        try:
            assert dialog.isVisible()
            assert not window._component_workspace.isVisible()
            size = dialog.view.symbol_size()
            begin = dialog.view.mapFromScene(QPointF(size.width() * .2, size.height() * .2))
            end = dialog.view.mapFromScene(QPointF(size.width() * .8, size.height() * .7))
            dialog.findChild(QToolButton, "symbolToolRectangle").click()
            viewport = dialog.view.viewport()
            qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=begin)
            qtbot.mouseMove(viewport, pos=end)
            qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
            results.append(dialog.artwork[-1])
            dialog.findChild(QPushButton, "symbolDrawingSave").click()
        finally:
            dialog.close()

    QTimer.singleShot(10, draw_and_save)
    _open_action(menu, "Edit Symbol")
    rectangle, = results
    assert rectangle.kind == "rectangle"
    assert window.component_library.designs[kind].artwork[-1] == rectangle
    part, = window.scene.parts.values()
    assert part.component["kind"] == kind
    assert part.definition == window.registry.get(kind)
    assert part._artwork[-1]["kind"] == rectangle.kind


def test_stock_alias_artwork_edits_keep_the_original_models_and_pcb_terminals(qtbot, tmp_path):
    window = _main_window(qtbot, tmp_path)
    component = window._ensure_component_workspace().component
    artwork = SymbolPrimitive("line", ((.1, .2), (.7, .3)), stroke="#5544aa")
    kinds = ["resistor-rectangle", "resistor-zigzag", "switch-spst", "switch-toggle", "relay-spdt", *sorted(CAPACITOR_VARIANT_KINDS)]

    def bindings(definition):
        return {pin["id"]: (pin["electricalType"], pin.get("enginePinId", pin["id"]),
                            tuple(pin.get("padNumbers", (pin.get("padNumber", pin["id"]),))))
                for pin in definition["pins"]}

    for index, kind in enumerate(kinds):
        original = window.registry.get(kind)
        assert component.select_kind(kind) and component.edit_drawing_button.isEnabled()
        draft = component.design()
        window.component_library.save(replace(draft, artwork=(*draft.artwork, artwork)), update_stock=True)
        window._on_component_design_saved(kind)
        window.place_component(kind, 150 + index * 180, 180)
        placed, = (part for part in window.scene.parts.values() if part.component["kind"] == kind)
        assert placed._artwork[-1]["stroke"] == artwork.stroke
        assert placed.render_kind == original["engineKind"]
        assert bindings(placed.definition) == bindings(original)


def test_edit_footprint_shortcut_opens_a_dedicated_window_and_skips_logical_tools(qtbot, tmp_path):
    window = _main_window(qtbot, tmp_path)
    package = _save_package(tmp_path, "LED-Direct", (Pad("1", "A"), Pad("2", "K", x=2.54)))
    window.footprint_assignments.save("led", FootprintBinding(str(package), {"A": ("1",), "K": ("2",)}),
                                      pin_ids=("A", "K"))
    dialog = _open_footprint(window)
    panel = dialog.findChild(FootprintEditorPanel, "footprintEditorPanel")
    qtbot.waitUntil(lambda: panel.footprint().name == "LED-Direct")
    assert dialog.isWindow() and dialog.windowTitle().startswith("Edit Footprint")
    assert dialog.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    assert not dialog.isModal() and panel.preview.isVisible()
    assert panel.footprint() == load_footprint(package)
    assert window._component_workspace is None or not window._component_workspace.isVisible()

    dialog.showMinimized()
    qtbot.waitUntil(dialog.isMinimized)
    assert _open_footprint(window) is dialog
    qtbot.waitUntil(lambda: not dialog.isMinimized())
    assert panel.footprint().name == "LED-Direct"
    assert dialog.close()

    menu = _menu(window, "power-ground")
    assert {action.text() for action in menu.actions() if not action.isEnabled()} >= {"Edit Footprint", "Edit Mapping"}
    menu.hide()


def test_dedicated_native_footprint_saves_and_keeps_an_unrelated_symbol_draft(qtbot, tmp_path, monkeypatch):
    window = _main_window(qtbot, tmp_path)
    package = _save_package(tmp_path, "LED-Draft", (Pad("1", "A"), Pad("2", "K", x=2.54)))
    binding = FootprintBinding(str(package), {"A": ("1",), "K": ("2",)})
    window.footprint_assignments.save("led", binding, pin_ids=("A", "K"))
    original = load_footprint(package)
    workspace = window._ensure_component_workspace("resistor")
    workspace.component.description.setText("Unfinished resistor symbol")
    symbol_draft = workspace.component.design()

    dialog = _open_footprint(window)
    panel = dialog.findChild(FootprintEditorPanel, "footprintEditorPanel")
    qtbot.waitUntil(lambda: panel.footprint().name == original.name)
    assert workspace.component.selected_kind == "resistor"
    assert workspace.component.design() == symbol_draft

    x = panel.findChild(QDoubleSpinBox, "footprintPadX")
    x.setValue(-1.37)
    draft = panel.footprint()
    assert draft.pads[0].x == pytest.approx(-1.37)
    window._autosave_open_tasks()
    recovery, = (window.data_dir / "drafts").glob(f"*{FOOTPRINT_DRAFT_SUFFIX}")
    assert load_footprint_draft(recovery) == draft
    assert window.footprint_assignments.get("led") == binding

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    assert not dialog.close()
    assert dialog.isVisible() and panel.footprint() == draft
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: ("", ""))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: warnings.append(_args))
    save = dialog.findChild(QPushButton, "saveFootprint")
    save.click()
    assert not warnings
    assigned = window.footprint_assignments.get("led")
    assert assigned.source != binding.source and assigned.pins == binding.pins
    assert load_footprint(assigned.source) == draft
    assert load_footprint(package) == original
    save.click()
    assert window.footprint_assignments.get("led") == assigned
    undo = dialog.findChild(QPushButton, "undoFootprintEdit")
    redo = dialog.findChild(QPushButton, "redoFootprintEdit")
    assert undo.isEnabled()
    undo.click()
    assert panel.footprint() == original
    redo.click()
    assert panel.footprint() == draft

    x.setValue(-2)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    assert dialog.close()
    dialog = _open_footprint(window)
    panel = dialog.findChild(FootprintEditorPanel, "footprintEditorPanel")
    qtbot.waitUntil(lambda: panel.footprint() == draft)
    assert workspace.component.selected_kind == "resistor"
    assert workspace.component.design() == symbol_draft
    assert dialog.close()


def test_dedicated_footprint_stays_open_when_model_development_closes(qtbot, tmp_path, monkeypatch):
    window = _main_window(qtbot, tmp_path)
    package = _save_package(tmp_path, "Independent LED", (Pad("1", "A"), Pad("2", "K", x=2.54)))
    binding = FootprintBinding(str(package), {"A": ("1",), "K": ("2",)})
    window.footprint_assignments.save("led", binding, pin_ids=("A", "K"))
    window.place_component("resistor", 100, 120)
    service = window.findChild(QMenu, "service-menu")
    development = next(action for action in service.actions() if action.text() == "Model Development")
    development.trigger()
    workspace = window._component_workspace
    assert workspace.isVisible() and workspace.component.selected_kind == "resistor"

    dialog = _open_footprint(window)
    pane = workspace.footprint_pane
    panel = pane.native
    qtbot.waitUntil(lambda: panel.footprint().name == "Independent LED")
    assert dialog.isAncestorOf(pane)
    assert workspace.close()
    assert not workspace.isVisible() and dialog.isVisible()
    assert window._component_workspace is workspace
    panel.findChild(QDoubleSpinBox, "footprintPadX").setValue(-.75)
    draft = panel.footprint()
    assert pane.has_unsaved_changes() and draft.pads[0].x == pytest.approx(-.75)

    window.dirty = False
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    assert not window.close()
    assert window.isVisible() and dialog.isVisible() and panel.footprint() == draft

    window.place_component("capacitor", 200, 120)
    development.trigger()
    assert window._component_workspace is workspace
    assert workspace.isVisible() and workspace.component.selected_kind == "capacitor"
    assert dialog.isVisible() and pane.component_kind == "led" and panel.footprint() == draft
    workspace.component.description.setText("Capacitor symbol draft")
    symbol_draft = workspace.component.design()

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    assert dialog.close()
    assert workspace.isVisible() and workspace.isAncestorOf(pane)
    assert pane.component_kind == workspace.component.selected_kind == "capacitor"
    assert workspace.component.design() == symbol_draft
    assert window.footprint_assignments.get("led") == binding


def test_dedicated_footprint_opens_kicad_pad_geometry_and_saves_a_local_copy(qtbot, tmp_path, monkeypatch):
    try:
        source = KiCadToolchain.discover().footprint_path("LED_THT:LED_D5.0mm")
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"Installed KiCad is unavailable: {error}")
    original = source.read_bytes()
    window = _main_window(qtbot, tmp_path)
    binding = FootprintBinding(str(source), {"A": ("1",), "K": ("2",)})
    window.footprint_assignments.save("led", binding, pin_ids=("A", "K"), pad_numbers=("1", "2"))
    dialog = _open_footprint(window)

    def pad_editor():
        return next((editor for editor in dialog.findChildren(KiCadPadEditor) if editor.isVisible()), None)

    qtbot.waitUntil(lambda: pad_editor() is not None, timeout=40000)
    editor = pad_editor()
    assert not editor.isWindow() and editor.canvas.isVisible()
    width = editor.findChild(QDoubleSpinBox, "modelKiCadPad_width")
    width.setValue(width.value() + .3)
    edited, = editor.edits.values()
    assert editor.save_button.isVisible() and editor.save_button.isEnabled()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _owner, title, issue: warnings.append((title, issue)))
    with qtbot.waitSignal(dialog.pane.saving_changed, check_params_cb=lambda saving: saving):
        editor.save_button.click()
    qtbot.waitUntil(lambda: bool(warnings) or window.footprint_assignments.get("led") != binding, timeout=40000)
    assert not warnings

    assigned = window.footprint_assignments.get("led")
    assert assigned.pins == binding.pins and source.read_bytes() == original
    assert Path(assigned.source).is_relative_to(window.data_dir)
    saved = load_footprint_source(assigned.source, "led", assigned.pins)
    saved_pad = next(pad for pad in saved.editable_pads if pad.number == edited.number)
    assert saved_pad.width == pytest.approx(edited.width)


def test_edit_mapping_switches_package_and_saves_the_assignment_used_by_pcb(qtbot, tmp_path, monkeypatch):
    window = _main_window(qtbot, tmp_path)
    window.place_component("led", 100, 200)
    first = _save_package(tmp_path, "First", (Pad("1", "A"), Pad("2", "K", x=2.54)))
    replacement = _save_package(tmp_path, "Replacement", (Pad("3"), Pad("4", x=4.0)))
    original = FootprintBinding(str(first), {"A": ("1",), "K": ("2",)})
    window.footprint_assignments.save("led", original, pin_ids=("A", "K"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(replacement), ""))
    menu = _menu(window, "led")

    def configure_mapping():
        dialog = window.findChild(FootprintMappingDialog, "modelFootprintMappingDialog")
        if dialog is None:
            return
        try:
            symbol = dialog.findChild(ComponentSymbolView, "mappingSymbolPreview")
            footprint = dialog.findChild(FootprintPreview)
            qtbot.waitUntil(lambda: dialog.available.text() == "1, 2")
            assert symbol.isVisible() and footprint.isVisible()
            assert symbol.mapToGlobal(symbol.rect().center()).x() < footprint.mapToGlobal(footprint.rect().center()).x()
            dialog.findChild(QPushButton, "mappingOpenFootprint").click()
            assert dialog.available.text() == "3, 4"
            assert window.footprint_assignments.get("led") == original
            table = dialog.findChild(QTableWidget, "modelFootprintMappingTable")
            rows = {table.item(row, 0).data(Qt.ItemDataRole.UserRole): row for row in range(table.rowCount())}
            table.item(rows["A"], 1).setText("4")
            table.item(rows["K"], 1).setText("3")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(10, configure_mapping)
    _open_action(menu, "Edit Mapping")
    binding = window.footprint_assignments.get("led")
    assert binding.pins == {"A": ("4",), "K": ("3",)}
    local = Path(binding.source)
    assert local.is_relative_to(window.data_dir)
    assert load_footprint(local).name == "Replacement"
    plan = build_board_plan(window.project, window.registry, PcbProject("Mapping test"), default_bindings={"led": binding})
    assert plan["parts"][0]["footprint"] == binding.source


def test_cancel_mapping_keeps_existing_footprint_draft_and_ignores_pending_replacement(qtbot, tmp_path, monkeypatch):
    window = _main_window(qtbot, tmp_path)
    first = _save_package(tmp_path, "Current", (Pad("1", "A"), Pad("2", "K", x=2.54)))
    other = _save_package(tmp_path, "Preview", (Pad("3"), Pad("4", x=4.0)))
    original = FootprintBinding(str(first), {"A": ("1",), "K": ("2",)})
    window.footprint_assignments.save("led", original, pin_ids=("A", "K"))
    workspace = window._ensure_component_workspace("led")
    pane = workspace.footprint_pane
    qtbot.waitUntil(lambda: workspace.footprint.footprint().name == "Current")
    workspace.footprint.name.setText("Unsaved change")
    draft = workspace.footprint.footprint()
    assert pane.has_unsaved_changes()

    choices = iter((str(other), str(tmp_path / "pending.kicad_mod")))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (next(choices), ""))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    pending = Event()
    release = Event()

    def failing_source(*_args):
        pending.set()
        release.wait(5)
        raise OSError("Test load failure after cancellation")

    monkeypatch.setattr(pane, "source_loader", failing_source)

    def cancel_draft():
        dialog = window.findChild(FootprintMappingDialog, "modelFootprintMappingDialog")
        if dialog is None:
            return
        try:
            chooser = dialog.findChild(QPushButton, "mappingOpenFootprint")
            chooser.click()
            assert dialog.available.text() == "3, 4"
            assert workspace.footprint.footprint() == draft
            chooser.click()
            qtbot.waitUntil(pending.is_set)
            assert not dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).isEnabled()
        finally:
            dialog.reject()

    menu = _menu(window, "led")
    QTimer.singleShot(10, cancel_draft)
    try:
        _open_action(menu, "Edit Mapping")
    finally:
        release.set()
    qtbot.waitUntil(lambda: not pane._tasks)
    assert window.footprint_assignments.get("led") == original
    assert pane.has_unsaved_changes() and workspace.footprint.footprint() == draft
    assert not warnings
