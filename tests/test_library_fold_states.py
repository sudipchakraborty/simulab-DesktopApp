"""Verify that library search does not overwrite a user's manually opened folders."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.grouped_library import GroupedLibraryComboBox
from simulab_desktop.ui.panels import LibraryPanel


def _group(tree, title):
    return next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).text(0) == title)


def test_components_starts_folded_and_search_preserves_manually_opened_categories(qtbot):
    library = LibraryPanel(create_registry())
    qtbot.addWidget(library)
    tree = library.tree
    assert not any(tree.topLevelItem(index).isExpanded() for index in range(tree.topLevelItemCount()))

    _group(tree, "RESISTORS").setExpanded(True)
    library.search.setText("Arduino Uno")
    controllers = _group(tree, "MICROCONTROLLER")
    assert controllers.isExpanded() and not controllers.isHidden()
    assert _group(tree, "RESISTORS").isHidden()

    controllers.setExpanded(False)
    library.refresh()
    assert _group(tree, "MICROCONTROLLER").isExpanded()
    library.search.clear()
    assert not _group(tree, "MICROCONTROLLER").isExpanded()
    assert _group(tree, "RESISTORS").isExpanded()
    library.refresh()
    assert _group(tree, "RESISTORS").isExpanded()


def test_grouped_picker_keeps_a_selected_item_from_opening_its_folder(qtbot):
    picker = GroupedLibraryComboBox()
    qtbot.addWidget(picker)
    picker.add_grouped_item("Resistor", "resistor", "Resistors")
    picker.add_grouped_item("Arduino Uno", "uno", "Controllers")
    picker.setCurrentIndex(picker.findData("uno"))
    picker.show()
    picker.showPopup()
    try:
        assert not _group(picker._tree, "Controllers").isExpanded()
        assert not _group(picker._tree, "Resistors").isExpanded()
        _group(picker._tree, "Resistors").setExpanded(True)
        picker._search.setText("Arduino Uno")
        assert _group(picker._tree, "Controllers").isExpanded()
        assert picker._tree.currentItem().text(0) == "Arduino Uno"
        picker._search.clear()
        assert not _group(picker._tree, "Controllers").isExpanded()
        assert _group(picker._tree, "Resistors").isExpanded()
        picker.hidePopup()
        picker.showPopup()
        assert not _group(picker._tree, "Controllers").isExpanded()
        assert _group(picker._tree, "Resistors").isExpanded()
    finally:
        picker.hidePopup()


@pytest.mark.parametrize("compact", [False, True])
def test_identity_labels_align_by_their_fields(qtbot, tmp_path, compact):
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, create_registry()), compact=compact)
    qtbot.addWidget(panel)
    panel.resize(500 if compact else 960, 700)
    panel.show()
    for field in (panel.entry, panel.models, panel.name, panel.kind, panel.category, panel.description):
        caption = next(label for label in panel.findChildren(QLabel) if label.buddy() is field)
        assert caption.alignment() & Qt.AlignmentFlag.AlignRight
        assert 0 <= field.x() - caption.geometry().right() - 1 <= 6
