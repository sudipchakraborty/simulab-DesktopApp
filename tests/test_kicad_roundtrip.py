"""Verify native KiCad handoff and edits without changing library originals."""

from dataclasses import replace
import subprocess

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QPushButton

from simulab_desktop.components import ComponentLibrary, SymbolPrimitive
from simulab_desktop.components.design import PinAppearance, component_definition, make_component_design
from simulab_desktop.components.kicad_symbols import KiCadSymbolLibrary
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.footprint_assignments import ComponentFootprintAssignments
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.project import FootprintBinding
from simulab_desktop.services.kicad_roundtrip import (
    apply_symbol_edit, launch_kicad_project, stage_footprint_edit, stage_symbol_edit,
)
from simulab_desktop.ui import kicad_edit_dialog
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.model_footprints import ModelFootprintEditor


def _led_draft():
    model = create_registry().get("led")
    draft = replace(make_component_design("my-led", "led", model), shape="rectangle", width=160, height=120)
    return draft, component_definition(draft, model)


def test_symbol_stage_and_update_preserve_the_native_model_and_pin_ids(tmp_path):
    draft, definition = _led_draft()
    edit = stage_symbol_edit(tmp_path, draft, definition)
    before = edit.item_file.read_text(encoding="utf-8")
    table = (edit.directory / "sym-lib-table").read_text(encoding="utf-8")
    assert table.startswith("(sym_lib_table\n") and "${KIPRJMOD}/SimuLab_Edit.kicad_sym" in table
    source = KiCadSymbolLibrary.load(edit.item_file).symbol(edit.item_name)
    assert [pin.number for pin in source.pins] == [pin.pin_id for pin in draft.pins]
    with pytest.raises(ValueError, match="Save"):
        edit.read_changes()

    edited = before.replace("(start -5 3.75)", "(start -4 2.75)")
    assert edited != before
    edit.item_file.write_text(edited, encoding="utf-8")
    updated = apply_symbol_edit(edit, draft)
    assert (updated.kind, updated.model, updated.properties) == (draft.kind, draft.model, draft.properties)
    assert [pin.pin_id for pin in updated.pins] == [pin.pin_id for pin in draft.pins]
    assert updated.body_bounds[0] > 0

    edit.item_file.write_text(edited.replace('(number "A"', '(number "7"'), encoding="utf-8")
    with pytest.raises(ValueError, match="pin numbers"):
        apply_symbol_edit(edit, draft)


def test_saved_per_pin_lead_length_is_exported_and_a_kicad_edit_replaces_it(tmp_path):
    registry = create_registry()
    model = registry.get("led")
    original, _ = _led_draft()
    draft = replace(original, pins=(replace(original.pins[0], lead_length=20.32), original.pins[1]))
    library_path = tmp_path / "components"
    ComponentLibrary(library_path, registry).save(draft)
    reopened = ComponentLibrary(library_path, create_registry())
    assert reopened.load() == []
    saved = reopened.designs[draft.kind]
    assert saved == draft
    edit = stage_symbol_edit(tmp_path / "kicad", saved, component_definition(saved, model))
    data = edit.item_file.read_text(encoding="utf-8")
    assert "(length 1.27)" in data
    edited = data.replace("(length 1.27)", "(length 2.54)")
    edit.item_file.write_text(edited, encoding="utf-8")
    updated = apply_symbol_edit(edit, saved)
    pin = updated.pins[0]
    assert pin.pin_id == saved.pins[0].pin_id and pin.lead_length is None
    assert abs(pin.kicad.point[0] - pin.kicad.inner_point[0]) * updated.width == pytest.approx(40.64, abs=.002)


def test_drawn_terminal_position_reopens_and_exports_with_same_direction(tmp_path):
    registry = create_registry()
    model = registry.get("led")
    original, _ = _led_draft()
    pin = replace(original.pins[0], lead_length=20.32, drawn_position=(.4, .75))
    draft = replace(original, pins=(pin, original.pins[1]))
    library_path = tmp_path / "components"
    ComponentLibrary(library_path, registry).save(draft)
    reopened = ComponentLibrary(library_path, create_registry())
    assert reopened.load() == []
    saved = reopened.designs[draft.kind]
    assert saved.pins[0] == pin
    edit = stage_symbol_edit(tmp_path / "kicad", saved, component_definition(saved, model))
    assert '(pin passive line (at -1 -1.875 0) (length 1.27)' in edit.item_file.read_text(encoding="utf-8")


def test_rotated_terminal_exports_with_fixed_wiring_point_and_accepts_kicad_orientation(tmp_path):
    original, _ = _led_draft()
    pin = replace(original.pins[0], lead_length=20.32, drawn_position=(.4, .75),
                  appearance=PinAppearance(direction=(0, 1), stroke="#ac4621"))
    draft = replace(original, pins=(pin, original.pins[1]))
    model = create_registry().get("led")
    edit = stage_symbol_edit(tmp_path, draft, component_definition(draft, model))
    native_geometry = "(at -1 -1.875 270) (length 1.27)"
    source = edit.item_file.read_text(encoding="utf-8")
    assert native_geometry in source
    edit.item_file.write_text(source.replace(native_geometry, "(at -1 -1.875 90) (length 1.27)"), encoding="utf-8")
    imported = apply_symbol_edit(edit, draft).pins[0]
    assert imported.pin_id == pin.pin_id and imported.appearance == PinAppearance(stroke="#ac4621")
    assert imported.kicad.inner_point[0] == pytest.approx(imported.kicad.point[0])
    assert imported.kicad.inner_point[1] < imported.kicad.point[1]


def test_exterior_body_and_unplaced_pin_are_exported_without_losing_the_pin(tmp_path):
    original, _ = _led_draft()
    native = replace(original.pins[0], appearance=PinAppearance(placed=False))
    draft = replace(original, body_bounds=(-.15, -.1, .85, .9), pins=(native, original.pins[1]))
    model = create_registry().get("led")
    edit = stage_symbol_edit(tmp_path, draft, component_definition(draft, model))
    document = KiCadSymbolLibrary.load(edit.item_file).symbol(edit.item_name)
    source = edit.item_file.read_text(encoding="utf-8")
    assert [(pin.number, pin.hidden) for pin in document.pins] == [(native.pin_id, True), ("K", False)]

    edit.item_file.write_text(source.replace("hide (name", "(name"), encoding="utf-8")
    restored = apply_symbol_edit(edit, draft).pins[0]
    assert restored.pin_id == native.pin_id and restored.appearance is None


def test_kicad_round_trip_preserves_native_body_and_separate_drawing_overlays(tmp_path):
    original, _ = _led_draft()
    default_outline = "#768956"
    overlay = SymbolPrimitive("line", ((.2, .3), (.8, .3)))
    draft = replace(original, artwork=(overlay,), outline_color=default_outline, body_outline_color="#d31755")
    model = create_registry().get("led")
    edit = stage_symbol_edit(tmp_path, draft, component_definition(draft, model))
    original_source = edit.item_file.read_text(encoding="utf-8")
    updated_source = original_source.replace("(start -5 3.75)", "(start -4 2.75)").replace(
        "(color 211 23 85 1)", "(color 17 127 38 1)")
    assert updated_source != original_source
    edit.item_file.write_text(updated_source, encoding="utf-8")
    edited = apply_symbol_edit(edit, draft)
    assert edited.shape == "rectangle" and edited.body_bounds[0] > 0
    assert edited.body_outline_color == "#117f26" and edited.outline_color == default_outline
    assert len(edited.artwork) == 1 and edited.artwork[0].stroke == default_outline


def test_real_kicad_reads_both_staged_libraries_and_returns_changed_footprint(tmp_path):
    try:
        kicad = KiCadToolchain.discover()
        source = kicad.footprint_path("LED_THT:LED_D5.0mm")
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"Installed KiCad is unavailable: {error}")
    draft, definition = _led_draft()
    edit = stage_symbol_edit(tmp_path, draft, definition)
    plots = tmp_path / "plots"
    plots.mkdir()
    result = subprocess.run([str(kicad.cli), "sym", "export", "svg", str(edit.item_file), "-o", str(plots)],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(plots.glob("*.svg"))

    original = source.read_bytes()
    footprint = stage_footprint_edit(tmp_path, source=source)
    assert (footprint.directory / "fp-lib-table").read_text(encoding="utf-8").startswith("(fp_lib_table\n")
    descriptor = kicad.preview_footprint(footprint.item_file)
    assert set(descriptor["pad_numbers"]) == {"1", "2"}
    changed = original.replace(b"(at 2.54 0)", b"(at 3.54 0)")
    assert changed != original
    footprint.item_file.write_bytes(changed)
    assert footprint.read_changes() == changed
    assert kicad.preview_footprint(footprint.item_file)["digest"] != descriptor["digest"]
    assert source.read_bytes() == original


def test_native_launch_uses_installed_kicad_manager_and_project(tmp_path):
    draft, definition = _led_draft()
    edit = stage_symbol_edit(tmp_path / "user folder", draft, definition)
    manager = tmp_path / "kicad.exe"
    manager.touch()
    calls = []
    launch_kicad_project(edit, manager, spawn=lambda args, **opts: calls.append((args, opts)))
    assert calls == [([str(manager), str(edit.project_file)], {"cwd": edit.directory})]


def _complete_edit(launcher, owner, button, changed):
    paths = []

    def launch(edit, executable):
        paths.append(edit.item_file)
        data = edit.item_file.read_bytes()
        replacement = changed(data)
        assert replacement != data
        edit.item_file.write_bytes(replacement)

    def accept():
        dialog = owner.findChild(kicad_edit_dialog.KiCadEditDialog)
        if dialog is not None:
            try:
                dialog.import_button.click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

    launcher.setattr(kicad_edit_dialog, "launch_kicad_project", launch)
    QTimer.singleShot(0, accept)
    button.click()
    assert paths
    return paths[0]


def test_component_button_returns_an_edited_draft_without_changing_the_saved_part(qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from simulab_desktop.footprints import geometry

    project = ComponentLibrary(tmp_path, create_registry())
    draft, _definition = _led_draft()
    project.save(draft)
    editor = ComponentEditorPanel(project, initial_kind=draft.kind, compact=True)
    qtbot.addWidget(editor)
    editor.show()
    monkeypatch.setattr(geometry, "installed_kicad_toolchain", lambda: SimpleNamespace(editor=tmp_path / "pcbnew.exe"))
    button = editor.findChild(QPushButton, "editComponentInKiCad")
    _complete_edit(monkeypatch, editor, button, lambda data: data.replace(b"(start -5 3.75)", b"(start -4 2.75)"))

    edited = editor.design()
    assert edited.body_bounds[0] > 0
    assert (edited.kind, edited.model) == (draft.kind, draft.model)
    assert project.designs[draft.kind] == draft
    assert editor._save()
    assert project.designs[draft.kind].body_bounds == edited.body_bounds


def test_footprint_button_returns_to_the_real_editable_preview_without_replacing_assignment(qtbot, tmp_path, monkeypatch):
    try:
        toolchain = KiCadToolchain.discover()
        original = toolchain.footprint_path("LED_THT:LED_D5.0mm")
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"Installed KiCad is unavailable: {error}")
    registry = create_registry()
    component = registry.get("led")
    saved = FootprintBinding("LED_THT:LED_D5.0mm", {"A": ("2",), "K": ("1",)})
    assignments = ComponentFootprintAssignments(tmp_path / "assignments")
    assignments.save("led", saved, pin_ids={"A", "K"}, pad_numbers={"1", "2"})
    editor = ModelFootprintEditor({"led": component}, directory=tmp_path / "footprints",
                                  assignments=assignments, toolchain_loader=lambda: toolchain)
    qtbot.addWidget(editor)
    editor.show()
    editor.select_kind("led")
    qtbot.waitUntil(lambda: editor.external_edit_button.isVisible() and editor.external_edit_button.isEnabled(), timeout=40000)
    original_bytes = original.read_bytes()
    staged = _complete_edit(monkeypatch, editor, editor.external_edit_button,
                            lambda data: data.replace(b"(at 2.54 0)", b"(at 3.54 0)"))
    qtbot.waitUntil(lambda: not editor._busy and editor._descriptor.path != original, timeout=40000)
    assert editor.svg.renderer().isValid()
    assert next(pad.x for pad in editor._descriptor.editable_pads if pad.number == "2") == pytest.approx(3.54)
    assert editor._descriptor.path.read_bytes() == staged.read_bytes()
    assert editor._mapping == saved.pins and assignments.get("led") == saved
    assert original.read_bytes() == original_bytes


def test_pcb_preview_refreshes_after_an_external_atomic_save(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.pcb.project import PcbProject
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    try:
        toolchain = KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"Installed KiCad is unavailable: {error}")
    board, updated = tmp_path / "original.kicad_pcb", tmp_path / "updated.kicad_pcb"
    plan = {"name": "Temporary board", "width": 50, "height": 40, "parts": []}
    toolchain.sync_board(board, plan)
    toolchain.sync_board(updated, {**plan, "width": 75})

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()
    workspace._toolchain = toolchain
    workspace._apply_project(PcbProject("Temporary board"), board=board)
    workspace._refresh_preview()
    qtbot.waitUntil(lambda: workspace._task is None and workspace.preview_stack.currentWidget() is workspace.preview,
                    timeout=40000)
    initial_size = workspace.plot_size.text()
    opened = []
    monkeypatch.setattr(KiCadToolchain, "open_editor", lambda _toolchain, path: opened.append(path))
    workspace.findChild(QAction, "pcbEditInKiCad").trigger()
    qtbot.waitUntil(lambda: opened == [board] and workspace._task is None, timeout=3000)

    updated.replace(board)
    qtbot.waitUntil(lambda: workspace._task is None and workspace.plot_size.text() != initial_size, timeout=15000)
    assert "75." in workspace.plot_size.text()
