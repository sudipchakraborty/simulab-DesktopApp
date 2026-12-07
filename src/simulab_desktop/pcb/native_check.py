"""@brief In-process checks for the saved PCB outline, copper, drills and connectivity."""

from math import isfinite

from .native_clearance import NativeClearance, arc_points, pad_polygon, polygon_edges, routing_rules
from .native_connectivity import net_connections


_TOLERANCE = 1e-6
_SCOPE = ("Local checks cover outline, track width, stored copper and fills, via dimensions, and unrouted nets. "
          "Custom design rules, high-speed constraints, zone refill, and fabrication sign-off require external review.")


def _issue(kind, description, items=(), *, severity="error"):
    return {"type": kind, "description": description, "severity": severity, "items": list(items)}


def _record(item, name, position):
    return {"uuid": item.get("uuid", ""), "description": name, "pos": dict(zip(("x", "y"), position))}


def _board_limit(project, key):
    value = project.get("board", {}).get("design_settings", {}).get("rules", {}).get(key, 0.)
    return value if type(value) in (int, float) and isfinite(value) and value >= 0. else 0.


class _LocalCheck:
    def __init__(self, inspection, project):
        design = inspection["design"]
        self.project = project
        self.rules = {}
        self.issues = []
        self.footprints = []
        # Old board files can omit an item's UUID. Give each ephemeral geometry row
        # a distinct identity so clearance checks still exclude only the item itself.
        self.design = {**design, **{
            key: [row if row.get("uuid") else {**row, "uuid": f"native-{key}-{index}"}
                  for index, row in enumerate(design.get(key, ()))]
            for key in ("pads", "tracks", "arcs", "vias")
        }}
        fills = [{"layers": (fill["layer"],), "net": fill["net"], "polygons": (fill["points"],)}
                 for fill in design.get("zone_fills", ())]
        # Stored filled polygons reflect the present copper. A zone's planning
        # boundary is not copper and can enclose other nets kept apart by its fill.
        self.space = NativeClearance({**self.design, "zones": fills})

    def _rule(self, net):
        if net not in self.rules:
            self.rules[net] = routing_rules(self.project, net)
        return self.rules[net]

    def _add(self, kind, description, record):
        self.issues.append(_issue(kind, description, (record,)))

    def _location_checks(self, item, record, layers, segments, radius, *, via=False):
        if any(layer not in self.space.layers for layer in layers):
            self._add("invalid_copper_layer", f"{record['description']} uses an inactive copper layer.", record)
            return
        net = item.get("net") or ""
        rules = self._rule(net)
        if self.space.rim and any(not self.space.inside(start, end, radius + rules.edge) for start, end in segments):
            self._add("copper_edge_clearance", f"{record['description']} is outside the board or too close to an edge.", record)
        if any(self.space.hits(start, end, layers, net, radius, rules, via=via, ignore=(item["uuid"],))
               for start, end in segments):
            self._add("clearance", f"{record['description']} is too close to other copper or a drilled hole.", record)

    def _check_track(self, track, points, name):
        net = track.get("net") or ""
        record = _record(track, f"{name} on {track['layer']} ({net or 'unassigned'})", points[0])
        minimum = self._rule(net).minimum_width
        if track["width"] + _TOLERANCE < minimum:
            self._add("track_width", f"{name} is {track['width']:g} mm wide. Board minimum is {minimum:g} mm.", record)
        segments = tuple(zip(points, points[1:]))
        self._location_checks(track, record, (track["layer"],), segments, max(0., track["width"] / 2))

    def _check_via(self, via):
        point = via["x"], via["y"]
        record = _record(via, f"Via ({via.get('net') or 'unassigned'})", point)
        minimum_diameter = _board_limit(self.project, "min_via_diameter")
        minimum_drill = _board_limit(self.project, "min_through_hole_diameter")
        minimum_ring = _board_limit(self.project, "min_via_annular_width")
        if via["size"] <= 0 or via["size"] + _TOLERANCE < minimum_diameter:
            self._add("via_diameter", f"Via diameter {via['size']:g} mm is outside the board limit.", record)
        if via["drill"] <= 0 or via["drill"] >= via["size"] or via["drill"] + _TOLERANCE < minimum_drill:
            self._add("drill_out_of_range", f"Via drill {via['drill']:g} mm is incompatible with its size or board limits.", record)
        elif (via["size"] - via["drill"]) / 2 + _TOLERANCE < minimum_ring:
            self._add("via_annular_width", f"Via annular ring is smaller than {minimum_ring:g} mm.", record)
        layers = tuple(via["layers"])
        if len(set(layers)) < 2:
            self._add("invalid_copper_layer", "Via must span at least two enabled copper layers.", record)
        elif via["size"] > 0:
            self._location_checks(via, record, layers, ((point, point),), via["size"] / 2, via=True)

    def _check_pad(self, pad):
        point = pad["x"], pad["y"]
        record = _record(pad, f"{pad['reference']} pad {pad['number']}", point)
        if pad.get("shape") in ("custom", "trapezoid", "chamfered_rect"):
            self.footprints.append(_issue("approximate_pad", "Advanced pad geometry uses a local clearance envelope.",
                                          (record,), severity="warning"))
        if pad["layers"] and all(size > 0 for size in pad["size"]):
            edges = tuple(polygon_edges(pad_polygon(pad)))
            self._location_checks(pad, record, pad["layers"], (*edges, (point, point)), 0.)

    def run(self):
        if not self.space.rim:
            self.issues.append(_issue("invalid_outline", "Edge.Cuts does not contain a supported closed board outline."))
        for track in self.design["tracks"]:
            self._check_track(track, (track["start"], track["end"]), "Track")
        for arc in self.design["arcs"]:
            self._check_track(arc, arc_points(arc["start"], arc["mid"], arc["end"]), "Copper arc")
        for via in self.design["vias"]:
            self._check_via(via)
        for pad in self.design["pads"]:
            self._check_pad(pad)


def check_document(inspection: dict, project: dict) -> dict:
    """@brief Report local PCB rule and connectivity results using the saved design.
    @param inspection Geometry from the native board inspector.
    @param project Existing project settings containing board minima and net-class defaults, or an empty object.
    @return Dict of violations, unconnected items, footprint warnings and the check's scope.
    """
    check = _LocalCheck(inspection, project)
    check.run()
    missing = []
    for net, guides in net_connections(inspection).items():
        for start, finish in guides:
            locations = (_record({}, "Unconnected copper endpoint", point) for point in (start, finish))
            missing.append({**_issue("unconnected_items", f"Unrouted connection on {net}.", locations), "net": net})
    return {"violations": check.issues, "unconnected_items": missing,
            "footprint_warnings": check.footprints, "scope": _SCOPE}
