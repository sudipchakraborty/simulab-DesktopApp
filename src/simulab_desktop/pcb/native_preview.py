"""@brief Read and draw saved PCB geometry without starting an external tool."""

from __future__ import annotations

from math import hypot, pi
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring

from .kicad import BoardAirwires
from .native_connectivity import net_connections
from .native_document import arc_geometry, inspect_board, load_board


_LAYER_COLORS = {
    "F.Cu": "#be504d", "B.Cu": "#4d7cbf", "F.SilkS": "#f2e991", "B.SilkS": "#a6b9ec",
    "F.Mask": "#b873cc", "B.Mask": "#8e67c3", "F.Paste": "#bfcacb", "B.Paste": "#c77276",
    "F.Fab": "#87ac9e", "B.Fab": "#a5a4cf", "F.CrtYd": "#cd81bc", "B.CrtYd": "#83acd4",
    "Edge.Cuts": "#dbdfbc", "Dwgs.User": "#99c9a3", "Cmts.User": "#9cbecf", "Margin": "#dc9b77",
}
_INNER_COLORS = ("#cf9a63", "#84b77e", "#c28fba", "#91bccb", "#ad9564", "#9b90c6")


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") if abs(value) > .0000005 else "0"


def _coordinate(point):
    return " ".join(_number(value) for value in point)


def _color(layer, monochrome):
    if monochrome:
        return "#141414"
    if layer in _LAYER_COLORS:
        return _LAYER_COLORS[layer]
    if layer.startswith("In") and layer.endswith(".Cu"):
        index = layer[2:-3]
        if index.isdecimal():
            return _INNER_COLORS[(int(index) - 1) % len(_INNER_COLORS)]
    return "#a1aebb"


def _ellipse(parent, x, y, rx, ry, **style):
    return SubElement(parent, "ellipse", cx=_number(x), cy=_number(y), rx=_number(rx), ry=_number(ry), **style)


def _rectangle(parent, left, top, width, height, **style):
    return SubElement(parent, "rect", x=_number(left), y=_number(top), width=_number(width), height=_number(height), **style)


def _arc_path(points):
    start, middle, end = points
    arc = arc_geometry(start, middle, end)
    if arc is None:
        return f"M {_coordinate(start)} L {_coordinate(middle)} L {_coordinate(end)}"
    _, radius, _, sweep = arc
    r = _number(radius)
    return f"M {_coordinate(start)} A {r} {r} 0 {int(abs(sweep) > pi)} {int(sweep > 0)} {_coordinate(end)}"


def _graphic(parent, graphic, ink):
    kind, points = graphic["kind"], graphic["points"]
    width = max(float(graphic.get("width", .12)), .01)
    style = {"stroke": ink, "stroke-width": _number(width), "fill": ink if graphic.get("fill") else "none"}
    if graphic.get("dash"):
        style["stroke-dasharray"] = f"{width * 6:g} {width * 3:g}"
    if kind == "line" and len(points) == 2:
        SubElement(parent, "path", d=f"M {_coordinate(points[0])} L {_coordinate(points[1])}", **style)
    elif kind == "arc" and len(points) == 3:
        SubElement(parent, "path", d=_arc_path(points), **style)
    elif kind == "circle" and len(points) == 2:
        (x, y), (ex, ey) = points
        radius = hypot(ex - x, ey - y)
        _ellipse(parent, x, y, radius, radius, **style)
    elif kind == "rect" and len(points) == 2:
        (x, y), (ex, ey) = points
        _rectangle(parent, min(x, ex), min(y, ey), abs(ex - x), abs(ey - y), **style)
    elif kind in ("rect", "poly", "curve") and len(points) >= 3:
        if kind == "curve" and len(points) == 4:
            start, *rest = points
            SubElement(parent, "path", d=f"M {_coordinate(start)} C {' '.join(map(_coordinate, rest))}", **style)
        else:
            SubElement(parent, "polygon", points=" ".join(map(_coordinate, points)), **style)


def _pad_layer(pad, layer):
    for name in pad.get("plot_layers", pad.get("layers", ())):
        if name == layer or (name.startswith("*.") and layer.endswith(name[1:])):
            return True
        if name == "F&B.Cu" and layer in ("F.Cu", "B.Cu"):
            return True
    return False


def _pad(parent, pad, ink):
    x, y = pad["x"], pad["y"]
    width, height = pad.get("size", (0., 0.))
    if width <= 0 or height <= 0:
        return
    transform = f"translate({_number(x)} {_number(y)}) rotate({_number(-pad.get('angle', 0))})"
    group = SubElement(parent, "g", transform=transform, fill=ink)
    shape = pad.get("shape")
    if shape == "circle":
        _ellipse(group, 0., 0., width / 2, height / 2)
    else:
        corners = {}
        if shape == "oval":
            corners["rx"] = _number(min(width, height) / 2)
        elif shape == "roundrect":
            corners["rx"] = _number(min(width, height) * pad.get("roundrect_ratio", .25))
        _rectangle(group, -width / 2, -height / 2, width, height, **corners)


def _text(parent, label, ink):
    text = label.get("text", "")
    if not text or label.get("hidden"):
        return
    at = label.get("at", (label.get("x", 0.), label.get("y", 0.)))
    size = label.get("size", (1., 1.))
    height = max(.05, size[-1] if isinstance(size, (tuple, list)) else size)
    justify = label.get("justify", ())
    transform = f"translate({_coordinate(at[:2])}) rotate({_number(-label.get('angle', 0))})"
    if "mirror" in justify:
        transform += " scale(-1 1)"
    anchor = "start" if "left" in justify else "end" if "right" in justify else "middle"
    baseline = 100 if "top" in justify else 35 if "bottom" not in justify else 0
    # Qt rounds very small SVG font sizes to integer pixels before transforming the item.
    # Set the font in a larger local coordinate system to keep millimeter-scale labels legible.
    transform += f" scale({_number(height / 100)})"
    attrs = {"font-size": "100", "font-family": "Segoe UI, sans-serif", "text-anchor": anchor}
    node = SubElement(parent, "text", x="0", y=_number(baseline), fill=ink, transform=transform, **attrs)
    node.text = text


def _draw_reference_images(canvas, images):
    for image in images:
        x, y = image["center"]
        width, height = image["width"], image["height"]
        attrs = {"xlink:href": "data:image/png;base64," + image["payload"], "opacity": _number(image["opacity"]),
                 "data-layer": image["layer"], "preserveAspectRatio": "none"}
        if image["angle"]:
            attrs["transform"] = f"rotate({_number(-image['angle'])} {_coordinate((x, y))})"
        SubElement(canvas, "image", x=_number(x - width / 2), y=_number(y - height / 2),
                   width=_number(width), height=_number(height), **attrs)


def _viewport(info):
    origin_x, origin_y = info.get("plot_origin") or (0., 0.)
    layout = [box for key in ("plot_bounds", "layout_bounds") if (box := info.get(key)) and len(box) == 4]
    if not layout:
        layout = [(origin_x, origin_y, origin_x + 100., origin_y + 80.)]
    left, top = min(box[0] for box in layout) - origin_x, min(box[1] for box in layout) - origin_y
    right, bottom = max(box[2] for box in layout) - origin_x, max(box[3] for box in layout) - origin_y
    margin = .75
    return left - margin, top - margin, max(1.5, right - left + 2 * margin), max(1.5, bottom - top + 2 * margin)


def _via_layer(via, layer, stack):
    span = tuple(via.get("layers", ()))
    if layer in span:
        return True
    if len(span) == 2 and all(name in stack for name in (*span, layer)):
        first, last = sorted((stack.index(span[0]), stack.index(span[1])))
        return first <= stack.index(layer) <= last
    return False


def _draw_layer(canvas, layer, design, stack, monochrome):
    ink = _color(layer, monochrome)
    group = SubElement(canvas, "g", **{"data-layer": layer})
    for fill in design.get("zone_fills", ()):
        if fill["layer"] == layer and len(fill["points"]) >= 3:
            style = {"fill-rule": "evenodd", "fill-opacity": "1" if monochrome else ".35"}
            SubElement(group, "polygon", points=" ".join(map(_coordinate, fill["points"])), fill=ink, **style)
    if not monochrome:
        for zone in design.get("zones", ()):
            if layer in zone["layers"]:
                for points in zone["polygons"]:
                    if len(points) >= 3:
                        _graphic(group, {"kind": "poly", "points": points, "width": .08, "dash": True}, ink)
    for track in design.get("tracks", ()):
        if track["layer"] == layer:
            _graphic(group, {"kind": "line", "points": (track["start"], track["end"]), "width": track["width"]}, ink)
    for track in design.get("arcs", ()):
        if track["layer"] == layer:
            _graphic(group, {"kind": "arc", "points": (track["start"], track["mid"], track["end"]),
                             "width": track["width"]}, ink)
    for pad in design.get("pads", ()):
        if _pad_layer(pad, layer) and not (layer.endswith(".Cu") and pad.get("kind") == "np_thru_hole"):
            _pad(group, pad, ink)
    for via in design.get("vias", ()):
        if _via_layer(via, layer, stack):
            radius = via["size"] / 2
            _ellipse(group, via["x"], via["y"], radius, radius, fill=ink)
    for graphic in design.get("graphics", ()):
        if graphic["layer"] == layer:
            _graphic(group, graphic, ink)
    for label in design.get("texts", ()):
        if label["layer"] == layer:
            _text(group, label, ink)


def _draw_holes(canvas, visible, design, stack, monochrome):
    ink = "#ffffff" if monochrome else "#e5edf5"
    holes = SubElement(canvas, "g", fill=ink)
    for pad in design.get("pads", ()):
        width, height = pad.get("drill") or (0., 0.)
        if width > 0. and height > 0. and any(_pad_layer(pad, layer) for layer in visible):
            x, y = pad.get("drill_at") or (pad["x"], pad["y"])
            angle = _number(-pad.get("angle", 0))
            if width == height:
                _ellipse(holes, x, y, width / 2, height / 2)
            else:
                _rectangle(holes, x - width / 2, y - height / 2, width, height,
                           rx=_number(min(width, height) / 2), transform=f"rotate({angle} {_number(x)} {_number(y)})")
    for via in design.get("vias", ()):
        if via.get("drill") and any(_via_layer(via, layer, stack) for layer in visible):
            radius = via["drill"] / 2
            _ellipse(holes, via["x"], via["y"], radius, radius)


def render_document(document, inspection: dict | None, layers, *, mirror: bool = False, monochrome: bool = False) -> bytes:
    """@brief Draw board, copper and component geometry in a physical-size SVG.
    @param document The parsed native PCB, used for inspection if the caller has no cached geometry.
    @param inspection Geometry from the same board revision, or None.
    @param layers Selected native layer names.
    @param mirror View the opposite side of the PCB.
    @param monochrome Draw in black and white.
    @return UTF-8 SVG bytes with view box coordinates relative to the board plot origin.
    """
    visible = tuple(dict.fromkeys(layers))
    if not visible:
        raise ValueError("Select at least one PCB layer.")
    model = inspect_board(document) if inspection is None else inspection
    info, design = model["info"], model["design"]
    left, top, width, height = _viewport(info)
    root = Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": f"{_number(width)}mm", "height": f"{_number(height)}mm",
        "viewBox": _coordinate((left, top, width, height)),
    })
    images = [image for image in design.get("images", ()) if image["layer"] in visible]
    if images:
        root.set("xmlns:xlink", "http://www.w3.org/1999/xlink")
    x, y = info.get("plot_origin") or (0., 0.)
    translate = f"translate({_number(-x)} {_number(-y)})"
    if mirror:
        translate = f"translate({_number(2 * left + width)} 0) scale(-1 1) {translate}"
    canvas = SubElement(root, "g", transform=translate, **{"stroke-linejoin": "round", "stroke-linecap": "round"})
    _draw_reference_images(canvas, images)
    stack = tuple(info.get("copper_layers", ()))
    rear_copper = tuple(layer for layer in reversed(stack) if layer in visible)
    drawing_layers = tuple(layer for layer in visible if layer not in stack and layer != "Edge.Cuts")
    for layer in (*rear_copper, *drawing_layers):
        _draw_layer(canvas, layer, design, stack, monochrome)
    _draw_holes(canvas, visible, design, stack, monochrome)
    if "Edge.Cuts" in visible:
        # The board outline remains legible above copper and footprint legends.
        outline = SubElement(canvas, "g", **{"data-layer": "Edge.Cuts"})
        for graphic in design.get("edges", ()):
            _graphic(outline, graphic, _color("Edge.Cuts", monochrome))
    return tostring(root, encoding="utf-8")


def airwires_for(inspection: dict) -> BoardAirwires:
    """@brief Return display guides between the saved board's disconnected copper groups.
    @param inspection Geometry from the same parsed board revision.
    @return Board-space origin and pairs of millimeter coordinates for the display overlay.
    """
    origin = tuple(inspection["info"].get("plot_origin") or (0., 0.))
    return BoardAirwires(origin, tuple(guide for paths in net_connections(inspection).values() for guide in paths))


def render_board(path: str | Path, layers, *, mirror: bool = False, monochrome: bool = False):
    """@brief Load, inspect and render a local PCB using one document revision.
    @param path Saved board path.
    @param layers Selected native layer names.
    @param mirror View the opposite side of the PCB.
    @param monochrome Draw in black and white.
    @return SVG, board information, airwires, airwire diagnostics, edit geometry and edit diagnostics.
    """
    document = load_board(path)
    inspection = inspect_board(document)
    svg = render_document(document, inspection, layers, mirror=mirror, monochrome=monochrome)
    return svg, inspection["info"], airwires_for(inspection), "", inspection["design"], ""
