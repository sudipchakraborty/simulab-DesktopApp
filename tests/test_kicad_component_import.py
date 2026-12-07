"""Verify editable KiCad imports through the native component library and board planner."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMenu, QMessageBox, QPushButton

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.components.artwork import SymbolPrimitive
from simulab_desktop.components.kicad_import import kicad_symbol_design
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan
from simulab_desktop.ui.canvas import ComponentItem


def _symbol():
    def pin(number, name, side, point, inner):
        return SimpleNamespace(number=number, pad_numbers=(number,), name=name, side=side, point=point, inner_point=inner,
                               electrical_type="passive", show_name=True, show_number=True)

    return SimpleNamespace(
        name="Test Connector", footprint="Connector:Test", reference="J", description="Two contacts", on_board=True,
        width=120, height=80,
        artwork=(SymbolPrimitive("rectangle", ((.25, .15), (.75, .85))),),
        pins=(pin("1", "A", "left", (.05, .35), (.25, .35)), pin("3", "B", "right", (.95, .65), (.75, .65))),
    )


def test_import_preserves_electrical_identity_and_builds_native_pcb_plan(qapp, tmp_path):
    symbol = _symbol()
    symbol.pins[0].pad_numbers = ("1", "2")
    design = kicad_symbol_design(symbol, "kicad-test-connector")
    library = ComponentLibrary(tmp_path, create_registry())
    library.save(design)

    registry = create_registry()
    assert not ComponentLibrary(tmp_path, registry).load()
    definition = registry.get(design.kind)
    assert definition["kicadFootprint"] == "Connector:Test"
    assert [(pin["id"], pin["padNumber"]) for pin in definition["pins"]] == [("1", "1"), ("3", "3")]
    assert definition["pins"][0]["padNumbers"] == ("1", "2")
    part = registry.create(design.kind)
    item = ComponentItem(part, definition, None)
    assert all(not pin.hasCursor() for pin in item.pins.values())
    assert item.pins["1"].pos().toTuple() == pytest.approx((6, 28))
    assert item._leads["1"].line().p1().toTuple() == pytest.approx((30, 28))

    other = registry.create(design.kind)
    circuit = {"schemaVersion": "1.4.0", "name": "Imported connector", "components": [part, other], "wires": []}
    binding = FootprintBinding("Connector:Test", {"1": ("1", "2"), "3": ("3",)})
    without_wires = build_board_plan(circuit, registry, PcbProject("Imported PCB"), default_bindings={design.kind: binding})
    first, second = (entry["pads"] for entry in without_wires["parts"])
    assert first["1"] == first["2"] and first["1"] != second["1"]
    circuit = connect(circuit, {"componentId": part["id"], "pinId": "1"},
                      {"componentId": other["id"], "pinId": "3"}, registry)
    plan = build_board_plan(circuit, registry, PcbProject("Imported PCB"), default_bindings={design.kind: binding})
    assert plan["parts"][0]["reference_prefix"] == "J"
    assert plan["parts"][0]["footprint"] == "Connector:Test"
    assert plan["parts"][0]["pads"]["1"] == plan["parts"][0]["pads"]["2"] == plan["parts"][1]["pads"]["3"]
    with pytest.raises(ValueError, match="schematic and PCB"):
        registry.engine_project(circuit)
    with pytest.raises(ValueError, match="KiCad symbol"):
        registry.browser_project(circuit)


def test_kicad_symbol_marked_off_board_stays_off_board(tmp_path):
    symbol = _symbol()
    symbol.on_board = False
    design = kicad_symbol_design(symbol, "kicad-graphic")
    registry = create_registry()
    ComponentLibrary(tmp_path, registry).save(design)
    reopened = create_registry()
    assert not ComponentLibrary(tmp_path, reopened).load()
    part = reopened.create(design.kind)
    circuit = {"schemaVersion": "1.4.0", "name": "Off-board symbol", "components": [part], "wires": []}
    assert build_board_plan(circuit, reopened, PcbProject("Off-board export"))["parts"] == []


def test_reimport_allocates_a_new_name_after_saving_the_first_draft(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.ui import kicad_symbol_library
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library)
    qtbot.addWidget(panel)

    class Chooser:
        def __init__(self, parent):
            self.selected_symbol = _symbol()

        def exec(self):
            return QDialog.DialogCode.Accepted

        def deleteLater(self):
            pass

    monkeypatch.setattr(kicad_symbol_library, "KiCadSymbolLibraryDialog", Chooser)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Save)
    button = panel.findChild(QPushButton, "importKiCadSymbol")
    button.click()
    first_kind = panel.design().kind
    button.click()
    assert first_kind in library.designs
    assert first_kind != panel.design().kind
    assert panel._save()


def test_save_installed_symbol_and_assign_its_real_footprint_from_model_development(qtbot, tmp_path):
    from simulab_desktop.components.kicad_symbols import installed_symbol_directory
    from simulab_desktop.ui.kicad_symbol_library import KiCadSymbolLibraryDialog
    from simulab_desktop.ui.main_window import MainWindow

    symbols = installed_symbol_directory()
    if symbols is None or not (symbols / "Transistor_BJT.kicad_sym").is_file():
        pytest.skip("Installed KiCad transistor symbol library is unavailable")
    try:
        toolchain = KiCadToolchain.discover()
        toolchain.footprint_path("Package_TO_SOT_THT:TO-92_Inline")
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"Installed KiCad footprint is unavailable: {error}")

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    next(action for action in window.findChild(QMenu, "service-menu").actions()
         if action.text() == "Model Development").trigger()
    workspace = window._component_workspace
    pane = workspace.footprint_pane
    errors = []

    def choose_symbol():
        dialog = workspace.findChild(KiCadSymbolLibraryDialog)
        try:
            installed = dialog.source.findData(str((symbols / "Transistor_BJT.kicad_sym").resolve()))
            assert installed > 0
            dialog.search.setText("2N3904")
            dialog.source.setCurrentIndex(installed)
            qtbot.waitUntil(dialog.use_symbol.isEnabled, timeout=15000)
            assert dialog.choices.currentIndex().data() == "2N3904"
            dialog.use_symbol.click()
        except Exception as error:
            errors.append(error)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()

    def save_mapping():
        dialog = pane.findChild(QDialog, "modelFootprintMappingDialog")
        try:
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        except Exception as error:
            errors.append(error)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()

    try:
        QTimer.singleShot(0, choose_symbol)
        workspace.findChild(QPushButton, "importKiCadSymbol").click()
        if errors:
            raise errors[0]
        design = workspace.component.design()
        assert design.kind not in window.registry.definitions
        assert design.name == "2N3904"
        assert workspace.component._save()
        qtbot.waitUntil(lambda: pane.map_button.isEnabled() and pane.component_kind == design.kind, timeout=45000)
        assert pane.svg.renderer().isValid()
        assert pane._mapping == {str(number): (str(number),) for number in range(1, 4)}
        QTimer.singleShot(0, save_mapping)
        pane.map_button.click()
        if errors:
            raise errors[0]
        assert window.footprint_assignments.get(design.kind).pins == pane._mapping

        window.place_component(design.kind, 450, 160)
        plan = build_board_plan(window.project, window.registry, PcbProject("Imported transistor"),
                                default_bindings=window.footprint_assignments.bindings())
        board = tmp_path / "imported.kicad_pcb"
        toolchain.sync_board(board, plan)
        assert b"TO-92_Inline" in board.read_bytes()
        assert plan["parts"][0]["reference_prefix"] == "Q"
    finally:
        workspace.hide()
        window.dirty = False
        window.close()
