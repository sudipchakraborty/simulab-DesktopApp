"""Cover project-wide annotation and the existing KiCad export path."""

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry


def test_reannotation_is_sheet_ordered_compact_and_keeps_valid_manual_prefixes():
    from simulab_desktop.core.designators import next_designator, reannotate_designators

    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    project["sheets"] = [{"id": "first"}, {"id": "second"}]
    far = {**registry.create("led", 5, 1), "sheetId": "second"}
    close = {**registry.create("led", 40, 5), "sheetId": "first"}
    manual = {**registry.create("led", 20, 5), "sheetId": "first"}
    manual["properties"]["designator"] = "X9"
    board = {**registry.create("uno", 10, 20), "sheetId": "first"}
    junction = {**registry.create("junction"), "sheetId": "first"}
    project["components"] = [far, close, manual, board, junction]
    assert registry.get("led")["designatorPrefix"] == "L"
    assert reannotate_designators(project, registry) == 4
    assert [part["properties"].get("designator") for part in project["components"]] == ["L2", "L1", "X1", "U1", None]
    assert reannotate_designators(project, registry) == 0
    assert next_designator(project, registry.create("led"), registry) == "L3"


def test_annotated_schematic_reference_reaches_ki_cad_plan():
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan

    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    resistor = registry.create("resistor")
    resistor["properties"]["designator"] = "EX7"
    project["components"] = [resistor]
    bindings = {resistor["id"]: FootprintBinding("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",
                                                  {"1": ("1",), "2": ("2",)})}
    plan = build_board_plan(project, registry, PcbProject("Annotated", bindings=bindings))
    assert plan["parts"][0]["reference"] == "EX7"


def test_library_preview_uses_the_reference_of_the_part_dropped_on_canvas(qtbot, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDropEvent

    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    window.place_component("uno", 170, 130)
    kind = "yd-esp32-s3"
    window._preview_library_component(kind, window.library.mapToGlobal(window.library.rect().center()))
    preview = window.component_preview
    assert preview.isVisible()
    assert preview.image._symbol.component["properties"]["designator"] == "U2"

    mime = QMimeData()
    mime.setData("application/x-simulab-component", kind.encode("utf-8"))
    for index, reference in enumerate(("U2", "U3"), start=2):
        drop = QDropEvent(QPointF(window.view.viewport().rect().center()), Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        window.view.dropEvent(drop)
        assert drop.isAccepted()
        placed = window.project["components"][-1]
        assert len(window.project["components"]) == index
        assert placed["properties"]["designator"] == reference
        assert preview.image._symbol.component["properties"] == placed["properties"]


def test_component_editor_saves_prefix_and_finds_component_by_library_group(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLineEdit, QPushButton, QTreeWidget

    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led")
    qtbot.addWidget(panel)
    panel.show()
    assert panel.designator.placeholderText() == "L?"
    panel.name.setText("Example controller")
    panel.category.setText("Experimentals")
    panel.designator.setText("p?")
    panel.save_button.click()
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert reopened.designs["example-controller"].designator_prefix == "P"

    panel.entry.setCurrentIndex(panel.entry.findData(""))
    panel.models.showPopup()
    model_search = panel.models.findChild(QLineEdit, "librarySearch")
    model_results = panel.models.findChild(QTreeWidget, "libraryResults")
    model_search.setText("resistor")
    groups = {model_results.topLevelItem(index).text(0): model_results.topLevelItem(index)
              for index in range(model_results.topLevelItemCount())}
    assert {"Optoelectronics", "Resistors"} <= groups.keys()
    assert any(groups["Resistors"].child(i).text(0) == "Resistor"
               for i in range(groups["Resistors"].childCount()))
    panel.models.hidePopup()
    panel.findChild(QPushButton, "searchComponentLibrary").click()
    search = panel.entry.findChild(QLineEdit, "librarySearch")
    tree = panel.entry.findChild(QTreeWidget, "libraryResults")
    search.setText("experimentals controller")
    assert tree.topLevelItemCount() == 1
    assert tree.topLevelItem(0).text(0) == "Experimentals"
    qtbot.keyClick(search, Qt.Key.Key_Return)
    assert panel.selected_kind == "example-controller"
    assert panel.designator.text() == "P?"
