"""Verify native PCB output and connectivity without a KiCad toolchain."""

from xml.etree import ElementTree

import pytest


_BOARD = '''(kicad_pcb
  (version 20260206)
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (25 "Edge.Cuts" user))
  (footprint "Test:LED" (layer "F.Cu") (at 15 17 90) (uuid "footprint-a")
    (property "Reference" "D1" (at 0 -3 90) (layer "F.SilkS") (effects (font (size 1 1))))
    (fp_circle (center 0 0) (end 2 0) (stroke (width 0.15) (type solid)) (fill no) (layer "F.SilkS"))
    (pad "1" thru_hole roundrect (at 2 0 90) (size 1.8 1.5) (drill 0.8)
      (layers "*.Cu" "*.Mask") (roundrect_rratio 0.25) (net "Signal & sense") (uuid "first")))
  (footprint "Test:Pad" (layer "F.Cu") (at 33 18) (uuid "footprint-b")
    (property "Reference" "J1" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1))))
    (pad "1" smd rect (at 0 0) (size 2 2) (layers "F.Cu" "F.Paste" "F.Mask")
      (net "Signal & sense") (uuid "last")))
  (segment (start 15 15) (end 20 15) (width 0.25) (layer "F.Cu") (net "Signal & sense") (uuid "track-a"))
  (gr_rect (start 10 11) (end 40 31) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts")))'''


def test_native_plot_keeps_board_coordinates_and_has_actual_copper_and_silk(tmp_path):
    from simulab_desktop.pcb.native_preview import render_board

    path = tmp_path / "control.kicad_pcb"
    path.write_text(_BOARD, encoding="utf-8")
    original = path.read_bytes()
    layers = ("F.Cu", "F.SilkS", "Edge.Cuts")
    svg, info, wires, wire_error, design, design_error = render_board(path, layers, mirror=True)

    assert not wire_error and not design_error
    assert info["plot_origin"] == pytest.approx((10, 11), abs=.1)
    assert {part["reference"] for part in info["footprint_locations"]} == {"D1", "J1"}
    first = next(pad for pad in design["pads"] if pad["uuid"] == "first")
    assert (first["x"], first["y"]) == pytest.approx((15, 15))
    assert len(wires.connections) == 1
    assert wires.connections[0][0] == pytest.approx((20, 15))
    assert wires.connections[0][1] == pytest.approx((33, 18))

    vector = ElementTree.fromstring(svg)
    assert vector.get("width", "").endswith("mm")
    assert b"scale(-1 1)" in svg and b"D1" in svg and b"J1" in svg
    assert b"Edge.Cuts" in svg and b"F.Cu" in svg
    assert path.read_bytes() == original


def test_native_connectivity_only_joins_copper_across_layers_at_a_plated_item():
    from simulab_desktop.pcb.native_connectivity import net_connections

    def pad(x, y, layer):
        return {"net": "SIGNAL", "x": x, "y": y, "layers": (layer,), "size": (1., 1.), "shape": "circle"}

    def track(start, end, layer):
        return {"net": "SIGNAL", "start": start, "end": end, "layer": layer, "width": .2}

    design = {
        "pads": [pad(0., 0., "F.Cu"), pad(10., 0., "B.Cu")],
        "tracks": [track((.5, 0.), (5., 0.), "F.Cu"), track((5., 0.), (9.5, 0.), "B.Cu")],
    }
    inspection = {"info": {"copper_layers": ("F.Cu", "B.Cu")}, "design": design}
    assert net_connections(inspection) == {"SIGNAL": (((5., 0.), (5., 0.)),)}

    design["vias"] = [{"net": "SIGNAL", "x": 5., "y": 0., "layers": ("F.Cu", "B.Cu"), "size": .6}]
    assert net_connections(inspection) == {}


def test_same_layer_filled_copper_is_part_of_local_connectivity():
    from simulab_desktop.pcb.native_connectivity import net_connections

    design = {
        "pads": [
            {"net": "GND", "x": x, "y": y, "layers": ("F.Cu",), "size": (1., 1.), "shape": "rect"}
            for x, y in ((2., 3.), (5., 4.))
        ],
        "zone_fills": [{"net": "GND", "layer": "F.Cu", "points": ((1., 1.), (6., 1.), (6., 5.), (1., 5.))}],
    }
    inspection = {"info": {"copper_layers": ("F.Cu", "B.Cu")}, "design": design}
    assert net_connections(inspection) == {}
    design["zone_fills"][0]["layer"] = "B.Cu"
    assert net_connections(inspection) == {"GND": (((2., 3.), (5., 4.)),)}
