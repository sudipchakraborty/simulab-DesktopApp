"""Check native pad editing behaviors that would otherwise change the exported geometry."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QSplitter, QTreeWidget, QVBoxLayout)


def test_native_footprint_component_search_uses_category_headings(qtbot, tmp_path):
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel

    editor = FootprintEditorPanel({
        "red-led": {"name": "Red indicator", "category": "Lights", "pins": []},
        "pot": {"name": "Potentiometer", "category": "Passive", "pins": []},
    }, directory=tmp_path)
    qtbot.addWidget(editor)
    editor.show()
    editor.findChild(QPushButton, "searchFootprintComponents").click()
    tree = editor.findChild(QTreeWidget, "libraryResults")
    assert [tree.topLevelItem(index).text(0) for index in range(tree.topLevelItemCount())] == ["Lights", "Passive"]
    search = editor.findChild(QLineEdit, "librarySearch")
    search.setText("pot")
    assert tree.topLevelItemCount() == 1 and tree.topLevelItem(0).text(0) == "Passive"
    qtbot.keyClick(search, Qt.Key.Key_Return)
    assert editor.footprint().component_kind == "pot"


def test_compact_editor_shows_round_pad_size_and_saves_both_dimensions(qtbot, tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, load_footprint
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel

    editor = FootprintEditorPanel({"led": {"name": "LED", "category": "Lights", "pins": []}},
                                  directory=tmp_path, initial_kind="led", compact=True, managed=True)
    qtbot.addWidget(editor)
    path = tmp_path / "led.simulab-footprint.json"
    first = Pad(number="1")
    editor.show_document(Footprint("LED", "led", (first, Pad(number="2", x=3.5))), path)
    editor.resize(450, 560)
    editor.show()

    selected = editor.findChild(QComboBox, "footprintPadSelection")
    selected.setCurrentIndex(selected.findText("2"))
    width = editor.findChild(QDoubleSpinBox, "footprintPadWidth")
    height = editor.findChild(QDoubleSpinBox, "footprintPadHeight")
    assert width.accessibleName() == "Diameter" and height.isHidden()
    viewport = editor.findChild(QScrollArea).viewport()
    assert viewport.rect().contains(width.mapTo(viewport, width.rect().center()))
    preview_before = editor.preview.grab().toImage()
    width.setValue(2.35)
    assert editor.preview.grab().toImage() != preview_before

    qtbot.mouseClick(editor.findChild(QPushButton, "saveFootprint"), Qt.MouseButton.LeftButton)
    untouched, pad = load_footprint(path).pads
    assert untouched == first
    assert (pad.width, pad.height) == (2.35, 2.35)

    shape = editor.findChild(QComboBox, "footprintPadShape")
    shape.setCurrentIndex(shape.findData("rect"))
    assert width.accessibleName() == "Width" and height.isVisible()
    height.setValue(1.75)
    qtbot.mouseClick(editor.findChild(QPushButton, "saveFootprint"), Qt.MouseButton.LeftButton)
    pad = load_footprint(path).pads[1]
    assert (pad.shape, pad.width, pad.height) == ("rect", 2.35, 1.75)

    shape.setCurrentIndex(shape.findData("roundrect"))
    corner_ratio = editor.findChild(QDoubleSpinBox, "footprintPadCornerRatio")
    assert corner_ratio.isVisible()
    corner_ratio.setValue(0.15)
    qtbot.mouseClick(editor.findChild(QPushButton, "saveFootprint"), Qt.MouseButton.LeftButton)
    pad = load_footprint(path).pads[1]
    assert (pad.shape, pad.corner_ratio) == ("roundrect", 0.15)


def test_kicad_round_pad_exposes_one_diameter_and_preserves_slotted_drill(qtbot):
    from simulab_desktop.footprints.geometry import KiCadPadGeometry
    from simulab_desktop.ui.footprint_edit_dialogs import KiCadPadEditor

    original = KiCadPadGeometry(0, "1", "circle", 0, 0, 1.8, 1.8, 0, "through_hole", 0.7, 0.9)
    editor = KiCadPadEditor((original,))
    qtbot.addWidget(editor)
    editor.show()

    width = editor.findChild(QDoubleSpinBox, "modelKiCadPad_width")
    height = editor.findChild(QDoubleSpinBox, "modelKiCadPad_height")
    assert width.accessibleName() == "Diameter" and height.isHidden()
    width.setValue(2.1)
    pad = editor.edits[0]
    assert (pad.width, pad.height, pad.drill_width, pad.drill_height) == (2.1, 2.1, 0.7, 0.9)

    shape = editor.findChild(QComboBox, "modelKiCadPadShape")
    shape.setCurrentIndex(shape.findData("oval"))
    assert width.accessibleName() == "Width" and height.isVisible()
    height.setValue(1.6)
    assert (editor.edits[0].width, editor.edits[0].height) == (2.1, 1.6)


def test_pad_settings_reveals_type_at_minimum_splitter_height(qtbot, tmp_path):
    from simulab_desktop.footprints import Footprint, Pad
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel

    editor = FootprintEditorPanel({"led": {"name": "LED", "category": "Lights", "pins": []}},
                                  directory=tmp_path, initial_kind="led", compact=True, managed=True)
    qtbot.addWidget(editor)
    editor.show_document(Footprint("LED", "led", (Pad(number="1"),)))
    editor.resize(450, 560)
    editor.show()
    editor.findChild(QSplitter).setSizes([1000, 0])

    settings = editor.findChild(QPushButton, "editFootprintPad")
    qtbot.mouseClick(settings, Qt.MouseButton.LeftButton)

    pad_type = editor.findChild(QComboBox, "footprintPadType")
    diameter = editor.findChild(QDoubleSpinBox, "footprintPadWidth")
    assert pad_type.visibleRegion().boundingRect() == pad_type.rect()
    assert diameter.visibleRegion().boundingRect() == diameter.rect()


def test_mounting_hole_disables_electrical_fields_and_matches_drill_diameter(qtbot, tmp_path):
    from simulab_desktop.ui.footprint_editor import FootprintEditor

    editor = FootprintEditor({"resistor": {"name": "Resistor", "category": "Passive", "pins": [
        {"id": "1", "label": "1"}, {"id": "2", "label": "2"},
    ]}}, directory=tmp_path, initial_kind="resistor")
    qtbot.addWidget(editor)
    editor.show()
    qtbot.mouseClick(editor.findChild(QPushButton, "addFootprintPad"), Qt.MouseButton.LeftButton)

    number = editor.findChild(QLineEdit, "footprintPadNumber")
    pin = editor.findChild(QComboBox, "footprintPadPin")
    pin.setCurrentIndex(pin.findData("2"))
    pad_type = editor.findChild(QComboBox, "footprintPadType")
    pad_type.setCurrentIndex(pad_type.findData("mounting_hole"))
    drill = editor.findChild(QDoubleSpinBox, "footprintPadDrill")
    drill.setValue(2.8)

    hole = editor.footprint().pads[0]
    assert (hole.number, hole.pin_id, hole.shape) == ("", "", "circle")
    assert (hole.width, hole.height, hole.drill) == (2.8, 2.8, 2.8)
    assert not number.isEnabled() and not pin.isEnabled()
    editor.hide()


def test_embedded_footprint_keeps_draft_when_catalog_pins_change(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel

    host = QDialog()
    qtbot.addWidget(host)
    resistor = {"name": "Resistor", "category": "Passive", "pins": [{"id": "2", "label": "Old terminal"}]}
    editor = FootprintEditorPanel({"resistor": resistor}, directory=tmp_path, initial_kind="resistor",
                                  compact=True, parent=host)
    QVBoxLayout(host).addWidget(editor)
    host.resize(450, 650)
    host.show()
    assert not editor.isWindow()
    assert editor.minimumSizeHint().width() <= 450
    qtbot.mouseClick(editor.findChild(QPushButton, "addFootprintPad"), Qt.MouseButton.LeftButton)
    pins = editor.findChild(QComboBox, "footprintPadPin")
    pins.setCurrentIndex(pins.findData("2"))
    editor.findChild(QDoubleSpinBox, "footprintPadX").setValue(1.25)
    draft = editor.footprint()

    led = {"name": "Indicator", "category": "Lights", "pins": [{"id": "A", "label": "Anode"}]}
    editor.set_components({"led": led, "resistor": {**resistor, "pins": [{"id": "1", "label": "New terminal"}]}})

    assert editor.footprint() == draft
    assert editor.findChild(QComboBox, "footprintComponent").findData("led") >= 0
    assert pins.currentData() == "2" and not pins.model().item(pins.currentIndex()).isEnabled()
    assert pins.findData("1") >= 0
    assert "Unavailable" in editor.findChild(QLabel, "footprintMappingStatus").text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    assert not editor.confirm_leave()
    assert not editor.select_component("led") and editor.footprint() == draft


def test_spacing_controls_move_selected_native_pad(qtbot, tmp_path):
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel

    editor = FootprintEditorPanel({"resistor": {"name": "Resistor", "category": "Passive", "pins": []}},
                                  directory=tmp_path, initial_kind="resistor")
    qtbot.addWidget(editor)
    editor.show()
    add_pad = editor.findChild(QPushButton, "addFootprintPad")
    qtbot.mouseClick(add_pad, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(add_pad, Qt.MouseButton.LeftButton)

    gap = editor.findChild(QDoubleSpinBox, "footprintPadEdgeGap")
    pitch = editor.findChild(QDoubleSpinBox, "footprintPadPitch")
    assert gap is not None and gap.isEnabled()
    gap.setValue(0.9)
    first, second = editor.footprint().pads
    assert first.x == 0 and second.x == 2.7
    pitch.setValue(2.54)
    assert editor.footprint().pads[1].x == 2.54
    assert gap.value() == 0.74
    outline_stroke = editor.findChild(QDoubleSpinBox, "footprintBodyLineWidth")
    outline_stroke.setValue(0.35)
    assert editor.footprint().body_line_width == 0.35
    editor.hide()
