"""Verify footprint previews and geometry edits against native source files."""

from dataclasses import replace

import pytest

from simulab_desktop.footprints import Footprint, Pad, save_footprint
from simulab_desktop.footprints.geometry import load_footprint_source, save_edited_footprint
from simulab_desktop.pcb.kicad import KiCadToolchain


def test_native_source_loads_geometry_without_kicad(tmp_path):
    path = tmp_path / "LED.simulab-footprint.json"
    document = Footprint("LED", "led", (Pad(number="1", pin_id="K"), Pad(number="2", pin_id="A", x=2.54)))
    save_footprint(path, document)

    source = load_footprint_source(str(path), "led")
    assert source.footprint == document
    assert source.pad_numbers == ("1", "2")
    assert source.svg == b""

    remapped = load_footprint_source(str(path), "led", {"A": ("1",), "K": ("2",)})
    assert [pad.pin_id for pad in remapped.footprint.pads] == ["A", "K"]
    assert load_footprint_source(str(path), "led").footprint == document


def test_stock_footprint_plot_and_edit_preserve_kicad_geometry(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))
    if toolchain.footprint_root is None:
        pytest.skip("KiCad stock footprint library not installed.")

    asset = load_footprint_source("Resistor_SMD:R_0603_1608Metric", "resistor", toolchain=toolchain)
    original = asset.path.read_bytes()
    assert asset.footprint is None and asset.pad_numbers == ("1", "2")
    assert b"<svg" in asset.svg and len(asset.editable_pads) == 2
    pad = next(pad for pad in asset.editable_pads if pad.number == "1")
    assert pad.shape == "roundrect" and pad.x == pytest.approx(-0.825)
    destination = tmp_path / "Resistor_Custom.kicad_mod"
    saved = save_edited_footprint(
        asset.path, destination, [replace(pad, x=-1.2, width=0.9)], toolchain=toolchain,
        expected_digest=asset.source_digest,
    )
    updated = load_footprint_source(str(saved), "resistor", toolchain=toolchain)
    new_pad = next(pad for pad in updated.editable_pads if pad.number == "1")
    assert (new_pad.x, new_pad.width) == pytest.approx((-1.2, 0.9))
    assert new_pad.shape == "roundrect"
    for element in (b"fp_rect", b"roundrect_rratio", b"model"):
        assert element in original and element in saved.read_bytes()
    assert asset.path.read_bytes() == original
    with pytest.raises(FileExistsError):
        save_edited_footprint(asset.path, destination, [pad], toolchain=toolchain)
    with pytest.raises(ValueError, match="changed"):
        save_edited_footprint(asset.path, tmp_path / "Stale.kicad_mod", [pad], toolchain=toolchain,
                             expected_digest="0" * 64)


def test_kicad_copy_changes_pad_type_shape_and_drill(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))
    if toolchain.footprint_root is None:
        pytest.skip("KiCad stock footprint library not installed.")

    source = load_footprint_source("Resistor_SMD:R_0603_1608Metric", "resistor", toolchain=toolchain)
    first, second = source.editable_pads
    assert first.kind == second.kind == "smd_front"
    new_path = tmp_path / "Different Pads.kicad_mod"
    save_edited_footprint(source.path, new_path, [
        replace(first, kind="through_hole", shape="circle", width=1.35, height=1.35,
                drill_width=0.65, drill_height=0.65),
        replace(second, kind="smd_bottom", shape="oval", x=2.175, width=1.5, height=1.15),
    ], toolchain=toolchain, expected_digest=source.source_digest)
    updated = load_footprint_source(new_path, "resistor", toolchain=toolchain)
    first, second = updated.editable_pads
    assert (first.kind, first.shape, first.drill_width, first.drill_height) == ("through_hole", "circle", 0.65, 0.65)
    assert (second.kind, second.shape, second.x, second.width, second.height) == ("smd_bottom", "oval", 2.175, 1.5, 1.15)
    written = new_path.read_text(encoding="utf-8")
    assert all(f'"{layer}"' in written for layer in ("B.Cu", "B.Paste", "B.Mask"))
    assert "fp_rect" in written and "model" in written
