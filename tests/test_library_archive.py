"""Verify portable library archives without starting Qt or the KiCad application."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from simulab_desktop import library_archive
from simulab_desktop.components import ComponentLibrary, make_component_design
from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import Footprint, Pad, export_kicad_footprint, load_footprint, save_footprint
from simulab_desktop.footprints.kicad_library import KiCadFootprintLibrary
from simulab_desktop.library_archive import export_library_archive, import_library_archive
from simulab_desktop.pcb.footprint_assignments import ComponentFootprintAssignments
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan


CUSTOM_KIND = "panel-led"
CUSTOM_MEMBER = f"components/{CUSTOM_KIND}.simulab-component.json"
KICAD_LIBRARY = "footprints/kicad-libraries"
PIN_MAP = {"A": ("1",), "K": ("2",)}


@pytest.fixture
def library_package(tmp_path):
    source = tmp_path / "source-profile"
    registry = create_registry()
    components = ComponentLibrary(source / "components", registry)
    custom = replace(make_component_design(CUSTOM_KIND, "led", registry.get("led")), name="Panel LED")
    stock = replace(make_component_design("led", "led", registry.get("led")), name="Edited stock LED")
    components.save(custom)
    components.save(stock, update_stock=True)

    footprint = Footprint("Panel LED package", CUSTOM_KIND, (
        Pad("1", "A", x=-1.27), Pad("2", "K", x=1.27),
    ))
    external = tmp_path / "external" / "panel-led.simulab-footprint.json"
    save_footprint(external, footprint, PIN_MAP)
    assignments = ComponentFootprintAssignments(source / "footprint-assignments")
    assignments.save(CUSTOM_KIND, FootprintBinding(str(external), PIN_MAP), pin_ids=PIN_MAP)

    kicad_source = tmp_path / "Panel Packages.pretty" / "Panel LED package.kicad_mod"
    export_kicad_footprint(kicad_source, footprint, PIN_MAP)
    imported = KiCadFootprintLibrary(source / KICAD_LIBRARY)
    managed, = imported.import_path(kicad_source.parent, lambda _folder, names: {name: ("1", "2") for name in names})

    package = tmp_path / "design-library.zip"
    report = export_library_archive(package, components, source)
    assert (report.components, report.assignments) == (len(components.catalog), 1)
    assert report.footprints >= 2
    external.unlink()

    workspace = new_workspace(registry)
    led, controller = registry.create(CUSTOM_KIND), registry.create("uno")
    workspace["circuit"]["components"] = [led, controller]
    workspace["circuit"] = connect(
        workspace["circuit"], {"componentId": controller["id"], "pinId": "D13"},
        {"componentId": led["id"], "pinId": "A"}, registry,
    )
    return package, footprint, managed, serialize_document(workspace, registry)


def _library_snapshot(destination):
    """Compare persisted library data while ignoring the stores' lock sidecars."""
    return {p.relative_to(destination): p.read_bytes() for p in destination.rglob("*")
            if p.is_file() and not p.name.endswith(".lock")}


def test_round_trip_library_preserves_symbols_footprints_and_runtime_mapping(tmp_path, library_package):
    package, footprint, source_kicad, circuit = library_package
    with ZipFile(package) as archive:
        assert {"manifest.json", "catalog/components.json", CUSTOM_MEMBER} <= set(archive.namelist())

    target = tmp_path / "target-profile"
    registry = create_registry()
    library = ComponentLibrary(target / "components", registry)
    result = import_library_archive(package, library, target)
    assert (result.components, result.footprints, result.assignments) == (2, 2, 1)
    assert set(result.component_kinds) == {CUSTOM_KIND, "led"}
    assert registry.get(CUSTOM_KIND)["name"] == "Panel LED"
    assert registry.get("led")["name"] == "Edited stock LED"
    assert registry.stock_definitions["led"]["name"] != "Edited stock LED"

    assignments = ComponentFootprintAssignments(target / "footprint-assignments")
    binding = assignments.get(CUSTOM_KIND)
    assert binding.pins == PIN_MAP
    copied_footprint = Path(binding.source)
    assert copied_footprint.is_relative_to(target)
    assert load_footprint(copied_footprint) == footprint
    imported_kicad, = KiCadFootprintLibrary(target / KICAD_LIBRARY).entries()
    assert (imported_kicad.library, imported_kicad.name, imported_kicad.pads) == (
        source_kicad.library, source_kicad.name, source_kicad.pads,
    )
    assert imported_kicad.path.read_bytes() == source_kicad.path.read_bytes()

    before = _library_snapshot(target)
    assert import_library_archive(package, library, target).component_kinds == ()
    assert _library_snapshot(target) == before

    reopened_registry = create_registry()
    reopened = ComponentLibrary(target / "components", reopened_registry)
    assert reopened.load() == []
    native = parse_document(circuit, reopened_registry)["circuit"]
    runtime = reopened_registry.engine_project(native)
    placed_led = native["components"][0]
    assert placed_led["kind"] == CUSTOM_KIND
    assert runtime["components"][0]["kind"] == "led" and runtime["wires"][0]["to"]["pinId"] == "A"
    plan = build_board_plan(native, reopened_registry, PcbProject("Imported library"),
                            default_bindings=assignments.bindings())
    package_use = next(part for part in plan["parts"] if part["id"] == placed_led["id"])
    assert package_use["footprint"] == binding.source and package_use["pads"]["1"]


def test_conflicting_design_leaves_existing_library_and_other_archive_entries_untouched(tmp_path, library_package):
    package, *_ = library_package
    target = tmp_path / "target-profile"
    registry = create_registry()
    library = ComponentLibrary(target / "components", registry)
    local = replace(make_component_design(CUSTOM_KIND, "led", registry.get("led")), name="Locally edited LED")
    library.save(local)
    before = _library_snapshot(target)
    stock_name = registry.get("led")["name"]

    with pytest.raises(ValueError):
        import_library_archive(package, library, target)

    assert _library_snapshot(target) == before
    assert library.designs == {CUSTOM_KIND: local}
    assert registry.get(CUSTOM_KIND)["name"] == local.name
    assert registry.get("led")["name"] == stock_name


def test_import_rolls_back_and_can_retry_when_footprint_assignment_cannot_be_written(
    tmp_path, library_package, monkeypatch,
):
    package, *_ = library_package
    target = tmp_path / "target-profile"
    registry = create_registry()
    library = ComponentLibrary(target / "components", registry)
    publish = library_archive._publish_file

    def fail_assignment(source, destination):
        if destination.parent.name == "footprint-assignments":
            assert (target / CUSTOM_MEMBER).is_file()
            assert KiCadFootprintLibrary(target / KICAD_LIBRARY).entries()
            raise OSError("The test assignment cannot be written")
        publish(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(library_archive, "_publish_file", fail_assignment)
        with pytest.raises(OSError, match="The test assignment cannot be written"):
            import_library_archive(package, library, target)

    assert _library_snapshot(target) == {}
    assert library.designs == {}
    assert CUSTOM_KIND not in registry.definitions
    assert registry.get("led")["name"] != "Edited stock LED"
    assert set(import_library_archive(package, library, target).component_kinds) == {CUSTOM_KIND, "led"}


@pytest.mark.parametrize("member", ("../escaped.txt", "footprints\\..\\escaped.txt", "plugin.py"))
def test_unexpected_archive_member_does_not_partially_install(tmp_path, library_package, member):
    package, *_ = library_package
    with ZipFile(package, "a") as archive:
        archive.writestr(member, "unexpected data")
    target = tmp_path / "target-profile"
    library = ComponentLibrary(target / "components", create_registry())

    with pytest.raises(ValueError):
        import_library_archive(package, library, target)

    assert not (tmp_path / "escaped.txt").exists()
    assert _library_snapshot(target) == {}
    assert library.designs == {}


def test_corrupted_component_definition_is_rejected_before_installing_other_entries(tmp_path, library_package):
    package, *_ = library_package
    corrupted = tmp_path / "corrupted-library.zip"
    invalid_design = b"{ invalid JSON"
    with ZipFile(package) as original, ZipFile(corrupted, "w") as archive:
        members = {name: original.read(name) for name in original.namelist()}
        manifest = json.loads(members["manifest.json"])
        manifest["files"][CUSTOM_MEMBER] = sha256(invalid_design).hexdigest()
        members["manifest.json"] = json.dumps(manifest).encode("utf-8")
        members[CUSTOM_MEMBER] = invalid_design
        for name, data in members.items():
            archive.writestr(name, data)
    target = tmp_path / "target-profile"
    library = ComponentLibrary(target / "components", create_registry())

    with pytest.raises(ValueError, match="Invalid component design JSON"):
        import_library_archive(corrupted, library, target)

    assert _library_snapshot(target) == {}
    assert library.designs == {}
