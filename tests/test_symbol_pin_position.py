"""Cover precise symbol pin placement through the editor and saved library."""

import pytest
from PySide6.QtWidgets import QDoubleSpinBox, QLineEdit, QTableWidget

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.component_editor import ComponentEditorPanel


def test_pin_edge_position_updates_the_preview_and_reopens_at_the_same_location(qtbot, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind="led", compact=True)
    qtbot.addWidget(panel)
    panel.findChild(QLineEdit, "componentDesignName").setText("Offset LED")
    pins = panel.findChild(QTableWidget, "componentDesignPins")
    position = panel.findChild(QDoubleSpinBox, "componentDesignPinPosition")
    assert position.value() == 0

    pins.setCurrentCell(0, 1)
    pins.cellWidget(0, 2).setCurrentIndex(pins.cellWidget(0, 2).findData("top"))
    position.setValue(32.5)
    assert panel.preview._symbol.pins["A"].pos().x() == pytest.approx(panel.design().width * .325)
    assert panel.preview._symbol.pins["A"].pos().y() == 0
    assert panel._save()

    reopened = create_registry()
    assert not ComponentLibrary(tmp_path, reopened).load()
    definition = reopened.get("offset-led")
    assert [pin["id"] for pin in definition["pins"]] == ["A", "K"]
    item = ComponentItem(reopened.create("offset-led"), definition, None)
    assert item.pins["A"].pos().x() == pytest.approx(panel.preview._symbol.pins["A"].pos().x())

    position.setValue(0)
    assert panel.preview._symbol.pins["A"].pos().x() == panel.design().width / 2


def test_pin_editor_reports_overlapping_terminal_origins(qtbot, tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led", compact=True)
    qtbot.addWidget(panel)
    panel.findChild(QLineEdit, "componentDesignName").setText("Overlap LED")
    pins = panel.findChild(QTableWidget, "componentDesignPins")
    position = panel.findChild(QDoubleSpinBox, "componentDesignPinPosition")

    pins.setCurrentCell(0, 1)
    pins.cellWidget(0, 2).setCurrentIndex(pins.cellWidget(0, 2).findData("top"))
    position.setValue(40)
    pins.setCurrentCell(1, 1)
    pins.cellWidget(1, 2).setCurrentIndex(pins.cellWidget(1, 2).findData("top"))
    position.setValue(40)
    assert "Pins A and K occupy the same position" in panel.status.text()
    assert not panel._save()

    position.setValue(60)
    assert panel._save()
