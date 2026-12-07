"""Tests for managed copies of native KiCad footprint libraries."""

import json
import shutil
import subprocess

import pytest

from simulab_desktop.core.documents import load_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints.kicad_library import KiCadFootprintLibrary
from simulab_desktop.paths import resource_path
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan


def _write_footprint(library, name, content=b"KiCad native geometry\n"):
    library.mkdir(parents=True, exist_ok=True)
    path = library / f"{name}.kicad_mod"
    path.write_bytes(content)
    return path


def test_import_preserves_source_and_survives_moving_the_library(tmp_path):
    source = tmp_path / "User footprints.pretty"
    original = _write_footprint(source, "A custom part")
    second = _write_footprint(source, "Solder jumper", b"Other geometry\n")
    calls = []

    def inspect(directory, items):
        calls.append(items)
        assert (directory / original.name).read_bytes() == original.read_bytes()
        return {items[0]: ("A1", "A2"), items[1]: ("1",)}

    root = tmp_path / "managed"
    store = KiCadFootprintLibrary(root)
    first = store.import_path(source, inspect)
    assert store.import_path(source, inspect) == first
    assert len(calls) == 1
    assert [(entry.library, entry.name, entry.pads) for entry in first] == [
        ("User footprints", "A custom part", ("A1", "A2")),
        ("User footprints", "Solder jumper", ("1",)),
    ]
    moved = source.rename(tmp_path / "Moved.pretty")
    assert [entry.path.read_bytes() for entry in first] == [
        (moved / original.name).read_bytes(), (moved / second.name).read_bytes(),
    ]
    assert KiCadFootprintLibrary(root).entries() == first


def test_reimporting_changed_single_footprint_keeps_existing_assignment(tmp_path):
    source = _write_footprint(tmp_path, "R custom", b"First geometry")
    store = KiCadFootprintLibrary(tmp_path / "managed")

    def inspect(_directory, items):
        return {item: ("1", "2") for item in items}

    original, = store.import_path(source, inspect)
    source.write_bytes(b"New geometry")
    updated, = store.import_path(source, inspect)
    assert original.path != updated.path
    assert original.copy_id != updated.copy_id
    assert original.path.read_bytes() == b"First geometry"
    assert updated.path.read_bytes() == b"New geometry"
    assert set(store.entries()) == {original, updated}


def test_rejected_library_publishes_no_partial_snapshot(tmp_path):
    source = tmp_path / "Broken.pretty"
    _write_footprint(source, "Valid")
    _write_footprint(source, "Broken")
    root = tmp_path / "managed"
    store = KiCadFootprintLibrary(root)

    def inspect(_directory, _items):
        raise ValueError("KiCad rejected Broken")

    with pytest.raises(ValueError, match="KiCad rejected Broken"):
        store.import_path(source, inspect)
    assert store.entries() == ()
    assert list(root.iterdir()) == []


def test_real_kicad_import_checks_numbered_copper_pads(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))
    if toolchain.footprint_root is None:
        pytest.skip("KiCad stock footprints are required for this integration check")
    source = toolchain.footprint_root / "Resistor_SMD.pretty" / "R_0805_2012Metric.kicad_mod"
    chosen = tmp_path / "My resistors.pretty"
    chosen.mkdir()
    shutil.copyfile(source, chosen / source.name)
    store = KiCadFootprintLibrary(tmp_path / "managed")
    result, = store.import_path(chosen, toolchain.inspect_footprints)
    assert result.name == source.stem
    assert result.pads == ("1", "2")
    assert result.path.read_bytes() == source.read_bytes()

    # The board uses the managed copy even when KiCad can no longer access the original folder.
    chosen.rename(tmp_path / "Original removed.pretty")
    registry = create_registry()
    circuit = load_document(resource_path("examples", "uno-blink.json"), registry)["circuit"]
    binding = FootprintBinding(str(result.path), {"1": ("2",), "2": ("1",)})
    project = PcbProject("Imported footprint board", bindings={"resistor-1": binding})
    board = tmp_path / "imported.kicad_pcb"
    plan = build_board_plan(circuit, registry, project)
    assert toolchain.sync_board(board, plan)["added"] == len(plan["parts"])
    details = subprocess.run([str(toolchain.python), "-c", """
import json, sys, pcbnew as pcb
board = pcb.LoadBoard(sys.argv[1])
r = board.FindFootprintByReference('R1')
d = board.FindFootprintByReference('D1')
pad = r.FindPadByNumber('1')
print(json.dumps({'smd': pad.GetAttribute() == pcb.PAD_ATTRIB_SMD,
                  'net': pad.GetNetname(), 'diode': d.FindPadByNumber('2').GetNetname(),
                  'footprint': str(r.GetFPID().GetLibItemName())}))
""", str(board)], capture_output=True, encoding="utf-8", check=True, timeout=30)
    data = json.loads(details.stdout)
    assert data["smd"] and data["net"] == data["diode"] and data["net"]
    assert data["footprint"] == result.name
