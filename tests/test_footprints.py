"""Real footprint document, validation, and KiCad export checks."""

from dataclasses import replace
import json

import pytest


def test_footprint_round_trip_preserves_named_pin_mapping(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, load_footprint, save_footprint

    footprint = Footprint(
        "LED_THT_5mm", "led",
        pads=(Pad(number="1", pin_id="A", x=-1.27), Pad(number="2", pin_id="C", x=1.27)),
        description='A 5 mm "indicator"', body_width=5, body_height=5,
    )
    path = tmp_path / "led.simulab-footprint.json"
    save_footprint(path, footprint, ["A", "C"])

    assert load_footprint(path) == footprint
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1


def test_invalid_mapping_or_geometry_cannot_replace_a_saved_footprint(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, load_footprint, save_footprint

    pad = Pad(number="1", pin_id="A")
    footprint = Footprint("Test_LED", "led", (pad,))
    path = tmp_path / "led.simulab-footprint.json"
    save_footprint(path, footprint, ["A", "C"])

    with pytest.raises(ValueError, match="unknown pin"):
        save_footprint(path, replace(footprint, pads=(replace(pad, pin_id="B"),)), ["A", "C"])
    with pytest.raises(ValueError, match="drill"):
        save_footprint(path, replace(footprint, pads=(replace(pad, drill=1.8),)), ["A", "C"])
    with pytest.raises(ValueError, match="duplicate pad number"):
        save_footprint(path, replace(footprint, pads=(pad, replace(pad, x=2.54))))

    assert load_footprint(path) == footprint


def test_invalid_native_documents_are_rejected_without_type_coercion(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, load_footprint, save_footprint

    path = tmp_path / "broken.simulab-footprint.json"
    save_footprint(path, Footprint("Test_LED", "led", (Pad(number="1"),)))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["pads"][0]["x"] = "2.54"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="X coordinate"):
        load_footprint(path)

    data["schema_version"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="schema version"):
        load_footprint(path)


def test_distinct_pads_cannot_share_a_centre_at_export_precision(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, export_kicad_footprint

    first = Pad(number="1", pin_id="A")
    second = Pad(number="2", pin_id="C", kind="smd", shape="rect", x=0.0000004, drill=0)
    footprint = Footprint("Test_LED", "led", (first, second))
    path = tmp_path / "Test_LED.kicad_mod"

    with pytest.raises(ValueError, match="same centre as row 1"):
        export_kicad_footprint(path, footprint, ["A", "C"])
    assert not path.exists()

    placed = replace(footprint, pads=(first, replace(second, x=2.54)))
    export_kicad_footprint(path, placed, ["A", "C"])
    assert path.is_file()


def test_mounting_holes_cannot_be_duplicated_at_the_same_centre():
    from simulab_desktop.footprints import Footprint, Pad, validate_footprint

    hole = Pad(kind="mounting_hole", width=2, height=2, drill=2)
    footprint = Footprint("Mounting_Bracket", "mounting-bracket", (hole, hole))

    assert any("same centre as row 1" in error for error in validate_footprint(footprint))


def test_kicad_export_distinguishes_copper_pads_from_a_mounting_hole(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, export_kicad_footprint

    footprint = Footprint(
        "Mixed_Pads", "test-component", description='A "quoted" description',
        body_width=10, body_height=6,
        pads=(
            Pad(number="1", pin_id="SIGNAL", shape="rect", x=-3, y=1.25),
            Pad(number="2", kind="smd", shape="oval", x=0, y=2, width=2, height=1, drill=0, rotation=90),
            Pad(kind="mounting_hole", x=3, y=-2, width=2, height=2, drill=2),
        ),
    )
    path = tmp_path / "Mixed_Pads.kicad_mod"
    export_kicad_footprint(path, footprint, ["SIGNAL"])

    contents = path.read_text(encoding="utf-8")
    assert '(descr "A \\"quoted\\" description")' in contents
    assert '(pad "1" thru_hole rect (at -3 1.25 0) (size 1.8 1.8) (drill 0.9) (layers "*.Cu" "*.Mask"))' in contents
    assert '(pad "2" smd oval (at 0 2 90) (size 2 1) (layers "F.Cu" "F.Paste" "F.Mask"))' in contents
    assert '(pad "" np_thru_hole circle (at 3 -2 0) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask"))' in contents
    assert '(fp_rect (start -5 -3) (end 5 3)' in contents


def test_footprint_outline_line_width_saves_exports_and_reads_older_files(tmp_path):
    from simulab_desktop.footprints import Footprint, Pad, export_kicad_footprint, load_footprint, save_footprint

    footprint = Footprint("Package", "led", (Pad(number="1"),), body_width=4, body_height=3, body_line_width=0.27)
    native = tmp_path / "Package.simulab-footprint.json"
    module = tmp_path / "Package.kicad_mod"
    save_footprint(native, footprint)
    assert load_footprint(native) == footprint
    export_kicad_footprint(module, load_footprint(native))
    assert '(stroke (width 0.27) (type default))' in module.read_text(encoding="utf-8")

    data = json.loads(native.read_text(encoding="utf-8"))
    del data["body_line_width"]
    native.write_text(json.dumps(data), encoding="utf-8")
    assert load_footprint(native).body_line_width == 0.1
