"""@brief Convert native PCB geometry into a board-scale 3D scene without a GUI dependency."""

from dataclasses import dataclass
from pathlib import Path

from shapely import GeometryCollection, LineString, Point, Polygon, make_valid, union_all
from shapely.geometry.polygon import orient

from .native_clearance import _edge_rings, arc_points
from .native_copper_pour import _graphic_geometry, _pad_geometry, _polygons
from .native_document import Node, inspect_board, load_board


Point2D = tuple[float, float]
Ring = tuple[Point2D, ...]


@dataclass(frozen=True)
class Board3DPolygon:
    """@brief A board-space face outline and interior holes, in millimeters."""

    outline: Ring
    holes: tuple[Ring, ...] = ()


@dataclass(frozen=True)
class Board3DSurface:
    """@brief The laminate and its visible artwork on one outer PCB surface."""

    substrate: tuple[Board3DPolygon, ...]
    copper: tuple[Board3DPolygon, ...]
    pads: tuple[Board3DPolygon, ...]
    silk: tuple[Board3DPolygon, ...]


@dataclass(frozen=True)
class Board3DScene:
    """@brief Board-space extrusion, physical thickness and outer surface layers."""

    bounds: tuple[float, float, float, float]
    thickness: float
    substrate: tuple[Board3DPolygon, ...]
    front: Board3DSurface
    back: Board3DSurface


def board_3d_scene(board: str | Path | Node) -> Board3DScene:
    """@brief Extract laminate, cutouts, drills, copper and silkscreen for 3D inspection.

    @param board PCB path or parsed native board document.
    @return Scene in PCB coordinates, with the front surface above the back surface.
    """
    document = board if isinstance(board, Node) else load_board(board)
    design = inspect_board(document)["design"]
    outline = _outline_geometry(design["edges"])
    general = document.get("general")
    thickness_value = general.get("thickness") if general else None
    thickness = thickness_value.number(default=1.6) if thickness_value else 1.6
    if thickness <= 0:
        raise ValueError("Set a positive PCB thickness to display the 3D board.")
    surfaces = ("F.Cu", "B.Cu")
    holes = {layer: [] for layer in surfaces}
    plated = {layer: [] for layer in surfaces}
    through_holes = []
    for pad in design["pads"]:
        hole = _pad_geometry(pad, drill=True, outside=False)
        if not hole.is_empty:
            through_holes.append(hole)
        for layer in surfaces:
            if layer in pad["layers"]:
                plated[layer].append(_pad_geometry(pad, outside=False))
    for via in design["vias"]:
        location = Point(via["x"], via["y"])
        hole = location.buffer(via["drill"] / 2, quad_segs=16)
        through = all(layer in via["layers"] for layer in surfaces)
        if through:
            through_holes.append(hole)
        for layer in surfaces:
            if layer in via["layers"]:
                plated[layer].append(location.buffer(via["size"] / 2, quad_segs=16))
                if not through:
                    holes[layer].append(hole)
    substrate = outline.difference(union_all(through_holes))
    if substrate.is_empty:
        raise ValueError("The PCB cutouts and drills leave no visible board laminate.")
    front, back = (_surface(design, layer, substrate.difference(union_all(holes[layer])), plated[layer])
                   for layer in surfaces)
    return Board3DScene(outline.bounds, thickness, _mesh(substrate), front, back)


def _outline_geometry(edges):
    rings = _edge_rings(edges)
    if not rings:
        raise ValueError("Close the PCB outline on Edge.Cuts before opening 3D View.")
    outline = GeometryCollection()
    for ring in rings:
        contour = Polygon(ring)
        if (not contour.is_valid or contour.area <= 0
                or (not outline.is_empty and outline.boundary.intersects(contour.boundary))):
            raise ValueError("3D View requires simple, closed Edge.Cuts contours that do not intersect.")
        outline = outline.symmetric_difference(contour)
    return outline


def _surface(design, layer, substrate, plated):
    copper = []
    for track in design["tracks"] + design["arcs"]:
        if track["layer"] == layer and track["width"] > 0:
            points = arc_points(track["start"], track["mid"], track["end"]) if "mid" in track else (track["start"], track["end"])
            copper.append(LineString(points).buffer(track["width"] / 2, quad_segs=8))
    copper.extend(make_valid(Polygon(fill["points"])) for fill in design["zone_fills"] if fill["layer"] == layer)
    copper.extend(_graphic_geometry(row) for row in design["graphics"] if row["layer"] == layer)
    silk_layer = layer[0] + ".SilkS"
    silk = (_graphic_geometry(row) for row in design["graphics"] if row["layer"] == silk_layer)

    def clip(shapes):
        return tuple(polygon for shape in shapes
                     for polygon in _mesh(shape if substrate.covers(shape) else substrate.intersection(shape)))

    return Board3DSurface(_mesh(substrate), clip(copper), clip(plated), clip(silk))


def _mesh(geometry):
    return tuple(Board3DPolygon(tuple(poly.exterior.coords[:-1]), tuple(tuple(ring.coords[:-1]) for ring in poly.interiors))
                 for poly in (orient(polygon) for polygon in _polygons(geometry)))
