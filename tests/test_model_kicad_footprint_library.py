"""Exercise KiCad footprint libraries from Model Development."""

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLineEdit, QListWidget

from simulab_desktop.footprints.geometry import FootprintSource
from simulab_desktop.pcb.footprint_assignments import ComponentFootprintAssignments
from simulab_desktop.pcb.project import FootprintBinding
from simulab_desktop.ui.model_footprints import ModelFootprintEditor


_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><rect width="24" height="24"/></svg>'


def _editor(qtbot, tmp_path, *, footprint="", toolchain=None):
    def load(source, _kind, _mapping):
        path = Path(source)
        if not path.is_absolute() and toolchain is not None:
            path = toolchain.footprint_path(source)
        return FootprintSource(path, None, ("1", "2"), _SVG, source_digest=sha256(path.read_bytes()).hexdigest())

    editor = ModelFootprintEditor(
        {"part": {"name": "Example imported symbol", "category": "KiCad", "pins": [{"id": "A", "padNumber": "1"},
                                                               {"id": "K", "padNumber": "2", "padNumbers": ("2", "3")}],
                  "kicadFootprint": footprint}},
        directory=tmp_path / "app-footprints",
        assignments=ComponentFootprintAssignments(tmp_path / "assignments"),
        source_loader=load,
        **({"toolchain_loader": lambda: toolchain} if toolchain is not None else {}),
    )
    qtbot.addWidget(editor)
    editor.show()
    return editor


def test_browse_and_import_footprint_library_reuses_the_pcb_snapshot(qtbot, tmp_path, monkeypatch):
    stock = tmp_path / "installed" / "LED_THT.pretty"
    stock.mkdir(parents=True)
    (stock / "LED_3mm.kicad_mod").write_bytes(b"stock geometry")
    custom = tmp_path / "Custom.pretty"
    custom.mkdir()
    custom_file = custom / "LED_Custom.kicad_mod"
    custom_file.write_bytes(b"custom geometry")

    def lookup_missing(_source):
        raise FileNotFoundError

    toolchain = SimpleNamespace(footprint_root=stock.parent, footprint_path=lookup_missing,
                                inspect_footprints=lambda _folder, names: {name: ("1", "2") for name in names})
    editor = _editor(qtbot, tmp_path, toolchain=toolchain)
    editor.select_kind("part")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(custom))

    failures = []

    def choose():
        dialog = editor.findChild(QDialog, "modelKiCadFootprintLibrary")
        try:
            assert dialog is not None
            group = dialog.findChild(QComboBox, "kicadFootprintGroup")
            choices = dialog.findChild(QListWidget, "kicadFootprintChoices")
            qtbot.waitUntil(lambda: group.findText("LED_THT") >= 0)
            group.setCurrentText("LED_THT")
            assert choices.item(0).text() == "LED_3mm"
            dialog.import_folder.click()
            qtbot.waitUntil(lambda: choices.count() == 1 and "LED_Custom" in choices.item(0).text())
            custom.rename(tmp_path / "moved.pretty")
            dialog.findChild(QLineEdit, "kicadFootprintFilter").setText("LED_Custom")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Open).click()
        except Exception as error:
            failures.append(error)
        finally:
            if dialog and dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose)
    qtbot.mouseClick(editor.library_button, Qt.MouseButton.LeftButton)
    if failures:
        raise failures[0]
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._descriptor.path.parent.name == "library.pretty"
    assert editor._descriptor.path.read_bytes() == b"custom geometry"
    assert editor._mapping == {"A": ("1",)}
    assert editor.imported_library.entries()[0].path == editor._descriptor.path
    assert editor.open_kicad_source("Custom:LED_Custom")
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._descriptor.path == editor.imported_library.entries()[0].path

    def save_mapping():
        dialog = editor.findChild(QDialog, "modelFootprintMappingDialog")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    QTimer.singleShot(0, save_mapping)
    qtbot.mouseClick(editor.map_button, Qt.MouseButton.LeftButton)
    binding = editor.assignments.get("part")
    assert Path(binding.source) == editor.imported_library.entries()[0].path
    assert binding.pins == {"A": ("1",)}


def test_declared_footprint_loads_supported_pad_numbers_and_honors_saved_assignment(qtbot, tmp_path):
    linked_footprint = tmp_path / "linked.kicad_mod"
    linked_footprint.write_bytes(b"declared KiCad package")
    editor = _editor(qtbot, tmp_path, footprint=str(linked_footprint))
    editor.select_kind("part")
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._descriptor.path == linked_footprint
    assert editor._mapping == {"A": ("1",)}

    current = tmp_path / "assigned.kicad_mod"
    current.write_bytes(b"existing package")
    editor.assignments.save("part", FootprintBinding(str(current), {"A": ("2",)}),
                            pin_ids=("A", "K"), pad_numbers=("1", "2"))
    editor.select_kind("part")
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._descriptor.path == current
    assert editor._mapping == {"A": ("2",)}


def test_connected_pin_stack_suggests_all_verified_pad_numbers(qtbot, tmp_path):
    source = tmp_path / "stack.kicad_mod"
    source.write_bytes(b"footprint for a connected pin stack")
    editor = _editor(qtbot, tmp_path)
    component = {"name": "Stacked pad symbol", "category": "KiCad", "kicadFootprint": str(source),
                 "pins": [{"id": "STACK", "padNumber": "1", "padNumbers": ("1", "2")}]}
    editor.set_components({"part": component})
    editor.select_kind("part")
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._mapping == {"STACK": ("1", "2")}


@pytest.mark.parametrize("custom_geometry", [b"different package geometry", b"stock package geometry"])
def test_declared_reference_requires_explicit_choice_for_different_stock_and_custom_copies(
    qtbot, tmp_path, custom_geometry,
):
    stock = tmp_path / "stock" / "LED_THT.pretty" / "LED_D3.0mm.kicad_mod"
    stock.parent.mkdir(parents=True)
    stock.write_bytes(b"stock package geometry")
    custom = tmp_path / "custom" / stock.parent.name / stock.name
    custom.parent.mkdir(parents=True)
    custom.write_bytes(custom_geometry)
    toolchain = SimpleNamespace(footprint_root=stock.parent.parent, footprint_path=lambda _source: stock)
    editor = _editor(qtbot, tmp_path, footprint="LED_THT:LED_D3.0mm", toolchain=toolchain)
    entry, = editor.imported_library.import_path(custom, lambda _directory, names: {name: ("1", "2") for name in names})

    editor.select_kind("part")
    qtbot.waitUntil(lambda: editor.library_button.isEnabled())
    if custom_geometry == stock.read_bytes():
        assert editor._descriptor.path in (stock, entry.path)
    else:
        assert editor._descriptor is None
        assert "Choose a footprint from the KiCad Library" in editor.status.text()

    assert editor.open_kicad_source(entry.path)
    qtbot.waitUntil(lambda: editor.map_button.isEnabled())
    assert editor._descriptor.path == entry.path
    assert stock.read_bytes() == b"stock package geometry"
