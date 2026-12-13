"""Check that the three desktop component selectors use the same catalog."""

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QPushButton

from simulab_desktop.components import ComponentDesign, ComponentLibrary
from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


_N16R8 = "yd-esp32-s3-n16r8"
_GROUPED_N16R8 = "yd-esp32-s3-n16r8-grouped"
_SCHEMATIC_ONLY = "schematic-reference"


@pytest.fixture
def catalog_window(qtbot, tmp_path):
    library = ComponentLibrary(tmp_path / "components", create_registry())
    library.save(ComponentDesign(
        kind=_SCHEMATIC_ONLY, model="", name="Schematic reference", pins=(), properties={},
        category="Schematic References", kicad_on_board=False,
    ))
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)

    def before_close(widget):
        if widget._component_workspace is not None:
            widget._component_workspace.hide()
        widget.dirty = False

    qtbot.addWidget(window, before_close_func=before_close)
    window.show()
    window.code_window.hide()
    return window


def _open_on_canvas_part(window, kind):
    window.place_component(kind, 200, 160)
    selected = window.project["components"][-1]
    window.scene.select_components([selected["id"]])
    window._open_component_workspace()
    return window._component_workspace


def _combo_entries(combo):
    rows = [
        (combo.itemData(row), (combo.itemText(row), combo.itemData(row, Qt.ItemDataRole.UserRole + 1)))
        for row in range(combo.count()) if combo.itemData(row)
    ]
    entries = dict(rows)
    assert len(entries) == len(rows), "A component appears more than once in a library selector."
    return entries


def _assert_catalog_parity(window, workspace):
    definitions = window.registry.definitions
    canvas = window.library.tree
    canvas_rows = {}
    for index in range(canvas.topLevelItemCount()):
        group = canvas.topLevelItem(index)
        for row in range(group.childCount()):
            item = group.child(row)
            kind = item.data(0, Qt.ItemDataRole.UserRole)
            assert kind not in canvas_rows
            canvas_rows[kind] = (item.text(0), group.text(0))

    symbols = _combo_entries(workspace.component.entry)
    footprints = _combo_entries(workspace.footprint.component)
    assert set(window.library.visible_kinds()) == set(canvas_rows) == set(definitions)
    assert set(symbols) == set(footprints) == set(definitions)
    for kind, (name, category) in canvas_rows.items():
        assert name == definitions[kind]["name"]
        assert symbols[kind][0] == footprints[kind][0] == name
        assert symbols[kind][1].casefold() == footprints[kind][1].casefold() == category.casefold()


def test_entire_catalog_stays_in_sync_for_local_designs_and_live_plugins(catalog_window, tmp_path, monkeypatch):
    window = catalog_window
    workspace = _open_on_canvas_part(window, "power-ground")
    _assert_catalog_parity(window, workspace)
    assert _SCHEMATIC_ONLY in window.component_library.designs
    panel = workspace.component
    panel.entry.setCurrentIndex(panel.entry.findData(_SCHEMATIC_ONLY))
    panel.name.setText("Renamed schematic reference")
    panel.save_button.click()
    assert window.registry.get(_SCHEMATIC_ONLY)["name"] == "Renamed schematic reference"
    _assert_catalog_parity(window, workspace)

    plugin = tmp_path / "synchronized_plugin.py"
    plugin.write_text(
        'def register(registry):\n'
        '    definition = registry.get("led")\n'
        '    definition.update(name="Plugin pilot light", category="Plugin Devices", engineKind="led")\n'
        '    registry.register("plugin-pilot-light", definition)\n',
        encoding="utf-8",
    )
    panel.description.setText("Draft description")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(plugin), ""))
    window._load_plugin()
    assert window.registry.get("plugin-pilot-light")["name"] == "Plugin pilot light"
    assert panel.description.text() == "Draft description"
    _assert_catalog_parity(window, workspace)


def test_both_n16r8_symbols_and_real_44_pad_footprints_follow_editor_selection(catalog_window, qtbot):
    window = catalog_window
    workspace = _open_on_canvas_part(window, _GROUPED_N16R8)
    symbol_selector = workspace.component.entry
    footprint_selector = workspace.footprint.component

    def check_controller(kind):
        assert workspace.component.selected_kind == workspace.footprint_pane.component_kind == kind
        assert symbol_selector.currentData() == footprint_selector.currentData() == kind
        definition = window.registry.get(kind)
        preview = workspace.component.preview._symbol
        assert (preview.width, preview.height) == (definition["symbol"]["width"], definition["symbol"]["height"])
        assert tuple(preview._artwork) == tuple(definition["symbol"]["artwork"])
        assert set(preview.pins) == {pin["id"] for pin in definition["pins"]}
        assert {"DEBUG", "CONSOLE"} <= set(preview.pins)

        qtbot.waitUntil(lambda: len(workspace.footprint.footprint().pads) == 44, timeout=5000)
        footprint = workspace.footprint.footprint()
        assert footprint.component_kind == kind
        assert {pad.pin_id: pad.number for pad in footprint.pads} == {
            pin["id"]: pin["padNumber"] for pin in definition["pins"] if "padNumber" in pin
        }
        assert {pad.number for pad in footprint.pads} == {str(number) for number in range(1, 45)}

    check_controller(_GROUPED_N16R8)
    assert footprint_selector.isEnabled()
    footprint_selector.setCurrentIndex(footprint_selector.findData(_N16R8))
    check_controller(_N16R8)
    symbol_selector.setCurrentIndex(symbol_selector.findData(_GROUPED_N16R8))
    check_controller(_GROUPED_N16R8)

    variant = "grouped-controller-copy"
    workspace.component.name.setText("Grouped controller copy")
    workspace.component.kind.setText(variant)
    workspace.component.save_variant_button.click()
    check_controller(variant)
    _assert_catalog_parity(window, workspace)
    circuit = new_workspace(window.registry, variant)["circuit"]
    projected = window.registry.engine_project(circuit)["components"][0]
    assert projected["kind"] == "yd-esp32-s3"
    assert projected["properties"]["memoryVariant"] == "N16R8"


def test_closing_drawing_saves_the_original_grouped_controller_and_its_placed_symbol(catalog_window, qtbot, tmp_path):
    window = catalog_window
    workspace = _open_on_canvas_part(window, _GROUPED_N16R8)
    panel = workspace.component
    definition = window.registry.get(_GROUPED_N16R8)
    original_name = definition["name"]
    artwork_index = 0
    pad_mapping = {pin["id"]: pin["padNumber"] for pin in definition["pins"] if "padNumber" in pin}
    placed_id = window.project["components"][-1]["id"]
    catalog_kinds = set(window.registry.definitions)
    assert panel.save_button.text() == "Save"
    assert panel.name.text() == original_name and panel.kind.text() == _GROUPED_N16R8
    assert len(pad_mapping) == 44

    def close_drawing(edit):
        dialog = panel.findChild(SymbolDrawingDialog)
        try:
            assert not any(button.text() == "Apply Drawing" for button in dialog.findChildren(QPushButton))
            if edit:
                dialog.shapes.setCurrentRow(artwork_index)
                assert dialog.stroke_width.isEnabled()
                dialog.stroke_width.set_unit("mm")
                dialog.stroke_width.setValue(.25)
                assert dialog.artwork[artwork_index].width == 4
            assert dialog.close()
        finally:
            if dialog.isVisible():
                dialog.done(QDialog.DialogCode.Rejected)

    QTimer.singleShot(0, lambda: close_drawing(False))
    panel.edit_drawing_button.click()
    assert _GROUPED_N16R8 not in window.component_library.designs
    QTimer.singleShot(0, lambda: close_drawing(True))
    panel.edit_drawing_button.click()
    assert panel.design().artwork[artwork_index].width == 4

    stored = window.component_library.designs[_GROUPED_N16R8]
    assert stored.name == original_name and stored.kind == _GROUPED_N16R8
    assert stored.artwork[artwork_index].width == 4
    assert window.scene.parts[placed_id].definition["symbol"]["artwork"][artwork_index]["width"] == 4
    assert panel.selected_kind == panel.entry.currentData() == workspace.footprint.component.currentData() == _GROUPED_N16R8
    assert set(window.registry.definitions) == catalog_kinds
    _assert_catalog_parity(window, workspace)
    qtbot.waitUntil(lambda: len(workspace.footprint.footprint().pads) == 44, timeout=5000)
    assert {pad.pin_id: pad.number for pad in workspace.footprint.footprint().pads} == pad_mapping

    reloaded_registry = create_registry()
    reloaded = ComponentLibrary(tmp_path / "components", reloaded_registry)
    assert reloaded.load() == []
    assert reloaded.designs[_GROUPED_N16R8] == stored
    reloaded_definition = reloaded_registry.get(_GROUPED_N16R8)
    assert reloaded_definition["name"] == original_name
    assert {pin["id"]: pin["padNumber"] for pin in reloaded_definition["pins"] if "padNumber" in pin} == pad_mapping


def test_nonphysical_parts_are_selectable_in_both_editors_without_fake_footprints(catalog_window):
    workspace = _open_on_canvas_part(catalog_window, "power-ground")
    for kind in ("power-ground", "junction", "debugger", _SCHEMATIC_ONLY):
        workspace.footprint.component.setCurrentIndex(workspace.footprint.component.findData(kind))
        assert workspace.component.selected_kind == workspace.footprint_pane.component_kind == kind
        assert workspace.component.entry.currentData() == workspace.footprint.component.currentData() == kind
        assert workspace.component.preview._symbol is not None
        assert not workspace.footprint.footprint().pads
        pane = workspace.footprint_pane
        guidance = f"{pane.source_label.text()} {pane.status.text()}".casefold()
        assert "footprint" in guidance and ("no " in guidance or "schematic" in guidance)
        assert not pane.new_button.isEnabled() and not pane.map_button.isEnabled()


def test_canvas_opens_the_stock_library_row_and_a_canceled_switch_keeps_both_panes(catalog_window, qtbot, monkeypatch):
    workspace = _open_on_canvas_part(catalog_window, "uno")
    symbols = workspace.component.entry
    footprints = workspace.footprint.component
    assert symbols.currentData() == footprints.currentData() == "uno"
    assert workspace.component.selected_kind == workspace.footprint_pane.component_kind == "uno"
    qtbot.waitUntil(lambda: not workspace.footprint_pane._tasks, timeout=20000)

    questions = []

    def cancel(_parent, title, *args):
        questions.append(title)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    workspace.component.name.setText("Unsaved controller variant")
    footprints.setCurrentIndex(footprints.findData("power-ground"))
    assert questions == ["Unsaved component"]
    assert symbols.currentData() == footprints.currentData() == "uno"
    assert workspace.component.selected_kind == workspace.footprint_pane.component_kind == "uno"
    assert workspace.component.name.text() == "Unsaved controller variant"
