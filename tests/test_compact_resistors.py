"""Verify stock resistor drawings and their electrical terminals in the native editor."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.component_editor import ComponentEditorPanel


@pytest.mark.parametrize(
    ("kind", "value"),
    [("resistor", 220), ("resistor-zigzag", 220), ("resistor-rectangle", 220),
     ("resistor-220", 220), ("resistor-470", 470), ("resistor-1000", 1000)],
)
def test_stock_resistor_has_a_compact_body_and_wireable_leads(qtbot, kind, value):
    registry = create_registry()
    resistor = registry.create(kind, 200, 160)
    other = registry.create("resistor", 350, 160)
    resistor["properties"]["designator"] = "R1"
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [resistor, other]})
    part = scene.parts[resistor["id"]]

    assert (part.width, part.height) == (84, 40)
    assert part.pins["1"].pos() == QPointF(0, 20)
    assert part.pins["2"].pos() == QPointF(84, 20)
    assert part.captions["legendOffset"].text() == "R1"
    assert part.captions["valueOffset"].text() == f"{value} Ω"

    part.setSelected(True)
    image = QImage(part.width, part.height, QImage.Format.Format_RGB32)
    background = QColor("#212931")
    image.fill(background)
    painter = QPainter(image)
    try:
        part.paint(painter, None)
    finally:
        painter.end()
    assert image.pixelColor(8, 20) != background
    assert image.pixelColor(76, 20) != background
    assert (image.pixelColor(42, 13) != background) == (kind == "resistor-rectangle")
    assert (image.pixelColor(42, 20) != background) == (kind != "resistor-rectangle")
    assert all(image.pixelColor(x, 2) == background for x in range(6, 78))

    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(600, 320)
    view.show()
    view.fit_circuit()
    first = part.pins["2"]
    second = scene.parts[other["id"]].pins["1"]
    for pin in (first, second):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(pin.scenePos()))
    [wire] = scene.project["wires"]
    assert (wire["from"], wire["to"]) == (first.endpoint, second.endpoint)


def test_stock_resistor_variant_saves_editable_zigzag_with_model_pins(qtbot, tmp_path):
    registry = create_registry()
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), compact=True)
    qtbot.addWidget(panel)
    entry = panel.findChild(QComboBox, "componentDesignEntry")
    entry.setCurrentIndex(entry.findData("resistor"))
    design = panel.design()
    assert (design.shape, design.width, design.height) == ("none", 84, 40)
    assert [shape.kind for shape in design.artwork] == ["line", "polyline", "line"]
    assert [pin.edge_position for pin in design.pins] == [50, 50]

    panel.findChild(QLineEdit, "componentDesignName").setText("My compact resistor")
    panel.findChild(QPushButton, "saveComponentDesign").click()
    reopened = create_registry()
    assert not ComponentLibrary(tmp_path, reopened).load()
    definition = reopened.get("my-compact-resistor")
    assert definition["engineKind"] == "resistor"
    assert [pin["id"] for pin in definition["pins"]] == ["1", "2"]
    assert [shape["kind"] for shape in definition["symbol"]["artwork"]] == ["line", "polyline", "line"]
