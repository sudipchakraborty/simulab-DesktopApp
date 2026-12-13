"""Verify the Model Development footprint workflow through the native UI."""

from pathlib import Path

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QLabel,
                               QLineEdit, QListWidget, QMenu, QMessageBox, QPushButton, QTableWidget)

from simulab_desktop.core import editing
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import load_footprint
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.project import build_board_plan
from simulab_desktop.ui.main_window import MainWindow


def _model_workspace(qtbot, path):
    window = MainWindow(create_registry(), data_dir=path, restore=False)

    def close(owner):
        owner.dirty = False
        if owner._component_workspace is not None:
            owner._component_workspace.hide()

    qtbot.addWidget(window, before_close_func=close)
    window.show()
    window.place_component("led")
    service = window.findChild(QMenu, "service-menu")
    action = next(action for action in service.actions() if action.text() == "Model Development")
    action.trigger()
    return window, window._component_workspace


def _modal_action(owner, name, callback):
    def act():
        dialog = owner.findChild(QDialog, name)
        try:
            callback(dialog)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()
    QTimer.singleShot(0, act)


def _set_pin_mapping(dialog, mapping):
    table = dialog.findChild(QTableWidget, "modelFootprintMappingTable")
    for row in range(table.rowCount()):
        pin = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        table.item(row, 1).setText(mapping[pin])


def test_actual_stock_preview_follows_selection_and_edits_flow_into_pcb(qtbot, tmp_path, monkeypatch):
    try:
        KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"KiCad unavailable: {error}")
    window, editor = _model_workspace(qtbot, tmp_path)
    pane = editor.footprint_pane
    preview = editor.findChild(QSvgWidget, "modelKiCadFootprintPreview")
    source = editor.findChild(QLabel, "modelFootprintSource")
    update = editor.findChild(QPushButton, "updateFootprintMapping")
    qtbot.waitUntil(lambda: preview.isVisible() and preview.renderer().isValid() and update.isEnabled(), timeout=25000)
    assert "LED_D5.0mm" in source.text()
    edit = editor.findChild(QPushButton, "editKiCadFootprint")
    assert edit.isVisible() and edit.isEnabled()
    assert edit.mapTo(editor, edit.rect().bottomLeft()).y() < preview.mapTo(editor, preview.rect().topLeft()).y()
    original = pane._descriptor
    original_bytes = original.path.read_bytes()

    def recolor(dialog):
        dialog.findChild(QLineEdit, "footprintPreviewColor_copper").setText("#34c7aa")
        dialog.findChild(QLineEdit, "footprintPreviewColor_outline").setText("#ef7d93")

    bounds = preview.renderer().viewBoxF()
    _modal_action(editor, "footprintPreviewColorsDialog", recolor)
    qtbot.mouseClick(editor.findChild(QPushButton, "footprintPreviewColors"), Qt.MouseButton.LeftButton)
    assert pane.preview_preferences.get("led").copper == "#34c7aa"
    assert pane.preview_preferences.get("led").outline == "#ef7d93"
    assert preview.renderer().viewBoxF() == bounds

    _modal_action(editor, "modelFootprintMappingDialog", lambda dialog: _set_pin_mapping(dialog, {"A": "1", "K": "2"}))
    qtbot.mouseClick(update, Qt.MouseButton.LeftButton)
    assert window.footprint_assignments.get("led").pins == {"A": ("1",), "K": ("2",)}

    moved = next(pad for pad in original.editable_pads if pad.number == "1")
    hole = next(pad for pad in original.editable_pads if pad.number == "2")

    def edit_pads(dialog):
        selected = dialog.findChild(QListWidget, "modelKiCadPadSelection")
        rows = {selected.item(row).data(Qt.ItemDataRole.UserRole): row for row in range(selected.count())}
        selected.setCurrentRow(rows[moved.index])
        width = dialog.findChild(QDoubleSpinBox, "modelKiCadPad_width")
        width.setValue(moved.width + 0.30)
        gap = dialog.findChild(QDoubleSpinBox, "modelKiCadPadEdgeGap")
        gap.setValue(gap.value() + 0.42)
        selected.setCurrentRow(rows[hole.index])
        pad_type = dialog.findChild(QComboBox, "modelKiCadPadType")
        pad_type.setCurrentIndex(pad_type.findData("mounting_hole"))
        width.setValue(1.8)

    _modal_action(editor, "modelKiCadPadEditor", edit_pads)
    qtbot.mouseClick(edit, Qt.MouseButton.LeftButton)
    assert not editor.component.isEnabled()
    assert not pane.confirm_leave()
    qtbot.waitUntil(lambda: update.isEnabled() and pane._descriptor.path != original.path, timeout=25000)
    assert editor.component.isEnabled()
    binding = window.footprint_assignments.get("led")
    assert Path(binding.source).is_file()
    assert binding.pins == {"A": ("1",)}
    saved_pad = next(pad for pad in pane._descriptor.editable_pads if pad.number == moved.number)
    assert abs(saved_pad.x - hole.x) == pytest.approx(abs(moved.x - hole.x) + 0.42)
    assert saved_pad.width == pytest.approx(moved.width + 0.30)
    saved_hole = next(pad for pad in pane._descriptor.editable_pads if pad.kind == "mounting_hole" and not pad.number)
    assert (saved_hole.width, saved_hole.height, saved_hole.drill_width, saved_hole.drill_height) == pytest.approx((1.8,) * 4)
    assert original.path.read_bytes() == original_bytes

    selector = editor.findChild(QComboBox, "footprintComponent")
    selector.setCurrentIndex(selector.findData("resistor"))
    qtbot.waitUntil(lambda: update.isEnabled() and preview.isVisible() and "DIN0207" in source.text(), timeout=25000)
    assert editor.component.selected_kind == "resistor"
    selector.setCurrentIndex(selector.findData("led"))
    qtbot.waitUntil(lambda: update.isEnabled() and preview.isVisible() and pane._descriptor.path == Path(binding.source), timeout=25000)

    window.place_component("resistor")
    led, resistor = window.project["components"]
    window.commit_project(editing.connect(window.project, {"componentId": led["id"], "pinId": "A"},
                                          {"componentId": resistor["id"], "pinId": "1"}, window.registry))
    service = window.findChild(QMenu, "service-menu")
    next(action for action in service.actions() if action.text() == "PCB Design").trigger()
    pcb = window._pcb_workspace
    plan = build_board_plan(window.project, window.registry, pcb.project, default_bindings=window.footprint_assignments.bindings())
    planned = next(part for part in plan["parts"] if part["id"] == led["id"])
    assert planned["footprint"] == binding.source and planned["pads"]["1"]
    destination = tmp_path / "verified.simulab-pcb.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    generate = pcb.findChild(QAction, "pcbUpdateFromSimulation")
    generate.trigger()
    qtbot.waitUntil(lambda: pcb.board_path is not None and pcb.board_path.is_file() and generate.isEnabled(), timeout=60000)
    assert pcb.preview_stack.currentWidget() is pcb.preview


def test_native_footprint_geometry_and_mapping_save_and_cancel_switch(qtbot, tmp_path, monkeypatch):
    window, editor = _model_workspace(qtbot, tmp_path)
    new = editor.findChild(QPushButton, "newFootprint")
    qtbot.waitUntil(new.isEnabled, timeout=25000)
    qtbot.mouseClick(new, Qt.MouseButton.LeftButton)
    editor.findChild(QLineEdit, "footprintName").setText("Local LED Package")
    add = editor.findChild(QPushButton, "addFootprintPad")
    qtbot.mouseClick(add, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(add, Qt.MouseButton.LeftButton)
    editor.findChild(QDoubleSpinBox, "footprintPadX").setValue(3.73)
    selector = editor.findChild(QComboBox, "componentDesignModel")
    with monkeypatch.context() as patches:
        patches.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
        selector.setCurrentIndex(selector.findData("resistor"))
    assert selector.currentData() == editor.footprint.footprint().component_kind == "led"

    _modal_action(editor, "modelFootprintMappingDialog", lambda dialog: _set_pin_mapping(dialog, {"A": "1", "K": "2"}))
    qtbot.mouseClick(editor.findChild(QPushButton, "updateFootprintMapping"), Qt.MouseButton.LeftButton)
    binding = window.footprint_assignments.get("led")
    assert binding.pins == {"A": ("1",), "K": ("2",)}
    saved = load_footprint(binding.source)
    assert [(pad.pin_id, pad.x) for pad in saved.pads] == [("A", 0.0), ("K", 3.73)]
    qtbot.mouseClick(editor.findChild(QPushButton, "loadAssignedFootprint"), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: editor.footprint_pane.pages.currentWidget() is editor.footprint)
    assert editor.footprint.footprint() == saved
