"""Exercise KiCad symbol discovery and conversion without Qt or KiCad processes."""

from pathlib import Path

import pytest

from simulab_desktop.components.kicad_symbols import KiCadSymbolLibrary, installed_symbol_directory


_LIBRARY = r'''
(kicad_symbol_lib (version 20251024) (generator test)
  (symbol "A_Base"
    (pin_numbers (hide yes))
    (property "Reference" "U")
    (property "Description" "A \"quoted\" test")
    (property "Footprint" "Test:Package")
    (symbol "A_Base_0_1"
      (rectangle (start -2.54 2.54) (end 2.54 -2.54)
        (stroke (width 0.15) (type default)) (fill (type background)))
      (arc (start -1 0) (mid 0 1) (end 1 0) (stroke (width 0.15) (type default)) (fill (type none)))
      (text "SIG" (at 0 -1 0) (effects (font (size 0.75 0.75)))))
    (symbol "A_Base_1_1"
      (pin input line (at -5.08 0 0) (length 2.54) (name "In") (number "1"))
      (pin output line (at 5.08 0 180) (length 2.54) (name "Out") (number "A2")))
    (symbol "A_Base_2_1"
      (pin power_in line (at 0 5.08 270) (length 2.54) (hide yes) (name "VCC") (number "3")))
    (symbol "A_Base_1_2"
      (circle (center 0 0) (radius 2) (stroke (width 0) (type default)) (fill (type none)))
      (pin input line (at -5.08 0 0) (length 2.54) (name "In") (number "1"))))
  (symbol "B Child" (extends "A_Base") (property "Value" "B")
    (on_board no) (property "Footprint" "Other:Package")))
'''


def _library(tmp_path, content=_LIBRARY):
    path = tmp_path / "Sample.kicad_sym"
    path.write_text(content, encoding="utf-8")
    return KiCadSymbolLibrary.load(path)


def test_symbol_library_resolves_inheritance_and_normalizes_actual_pin_ends(tmp_path):
    catalog = _library(tmp_path)
    assert catalog.names == ("A_Base", "B Child")
    symbol = catalog.symbol("B Child")
    assert symbol.reference == "U"
    assert symbol.description == 'A "quoted" test'
    assert symbol.footprint == "Other:Package"
    assert not symbol.on_board
    assert symbol.unit_count == 2 and symbol.alternate_style
    assert [item.kind for item in symbol.artwork] == ["rectangle", "polyline", "text"]
    assert symbol.artwork[1].points[0][1] > symbol.artwork[1].points[len(symbol.artwork[1].points)//2][1]
    first, second = symbol.pins
    assert (first.number, first.name, first.side, first.electrical_type) == ("1", "In", "left", "input")
    assert (second.number, second.name, second.side) == ("A2", "Out", "right")
    assert first.point[1] == first.inner_point[1] == second.point[1] == second.inner_point[1] == .5
    span = second.point[0] - first.point[0]
    assert (first.inner_point[0] - first.point[0]) / span == pytest.approx(.25)
    assert (second.point[0] - second.inner_point[0]) / span == pytest.approx(.25)
    assert (first.x, first.y, first.length) == (-5.08, 0, 2.54)
    assert first.show_name and not first.show_number
    assert any("unit" in notice.lower() for notice in symbol.notices)


def test_units_and_alternate_style_include_only_common_and_selected_items(tmp_path):
    catalog = _library(tmp_path)
    assert catalog.unit_styles("B Child") == ((1, 2), (1,))
    second = catalog.symbol("A_Base", unit=2)
    assert not second.alternate_style
    assert [pin.number for pin in second.pins] == ["3"]
    pin = second.pins[0]
    assert pin.side == "top" and pin.hidden and not pin.show_name
    assert pin.point[1] < pin.inner_point[1]
    alternate = catalog.symbol("A_Base", style=2)
    assert [pin.number for pin in alternate.pins] == ["1"]
    assert [item.kind for item in alternate.artwork] == ["ellipse"]
    with pytest.raises(ValueError, match="style"):
        catalog.symbol("A_Base", unit=2, style=2)


def test_pin_identity_conflicts_are_explicit(tmp_path):
    source = _LIBRARY.replace('pin output line (at 5.08 0 180)', 'pin no_connect line (at -5.08 0 180)')
    with pytest.raises(ValueError, match="unconnected"):
        _library(tmp_path, source).symbol("A_Base")
    source = _LIBRARY.replace('(number "A2")', '(number "1")')
    with pytest.raises(ValueError, match="multiple connection points"):
        _library(tmp_path, source).symbol("A_Base")


def test_connected_pin_stacks_preserve_every_physical_pad(tmp_path):
    source = _LIBRARY.replace('(number "1")', '(number "[A1-A3,7,9-10]")').replace(
        'pin output line (at 5.08 0 180)', 'pin passive line (hide yes) (at -5.08 0 0)',
    ).replace('(number "A2")', '(number "B1")')
    symbol = _library(tmp_path, source).symbol("A_Base")
    assert len(symbol.pins) == 1
    pin = symbol.pins[0]
    assert pin.number == "A1" and pin.electrical_type == "input" and not pin.hidden
    assert pin.pad_numbers == ("A1", "A2", "A3", "7", "9", "10", "B1")
    assert any("stack" in notice.lower() for notice in symbol.notices)


@pytest.mark.parametrize("number", ["[1-A2]", "[3-1]", "[1-201]", "[1,2", "[]"])
def test_invalid_or_unbounded_stack_notation_is_reported(tmp_path, number):
    source = _LIBRARY.replace('(number "1")', f'(number "{number}")')
    with pytest.raises(ValueError, match="stack"):
        _library(tmp_path, source).symbol("A_Base")


def test_rejects_physical_pin_number_longer_than_pcb_mapping_supports(tmp_path):
    number = "A" * 65
    source = _LIBRARY.replace('(number "1")', f'(number "{number}")')
    with pytest.raises(ValueError, match="64 printable characters"):
        _library(tmp_path, source).symbol("A_Base")


def test_malformed_empty_and_cyclic_libraries_are_reported(tmp_path):
    with pytest.raises(ValueError, match="incomplete"):
        _library(tmp_path, '(kicad_symbol_lib (symbol "Missing End")')
    with pytest.raises(ValueError, match="symbol library"):
        _library(tmp_path, '(other_file_type (symbol "Not a library"))')
    catalog = _library(tmp_path, '(kicad_symbol_lib (symbol "A" (extends "B")) (symbol "B" (extends "A")))')
    with pytest.raises(ValueError, match="inheritance cycle"):
        catalog.symbol("A")


def test_can_discover_an_injected_kicad_symbol_directory(tmp_path):
    catalog = _library(tmp_path)
    assert installed_symbol_directory(environment={"KICAD10_SYMBOL_DIR": str(catalog.path.parent)}) == Path(tmp_path)
