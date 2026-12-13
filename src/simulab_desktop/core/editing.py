"""@brief Immutable portable circuit edits with explicit endpoint connectivity."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from uuid import uuid4

from .registry import ComponentRegistry
from .netlist import endpoint_key, has_endpoint
from .no_connect import NO_CONNECT_PINS, supports_no_connect
from .schematic_geometry import (DEFAULT_WIRE_ROUTING, Point, common_wire_offset, compact_wire_route,
                                 set_wire_color, split_wire_route, validate_wire_routing, wire_route_bias)
from .sheets import component_sheet_id, project_sheets


def _coordinate(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 100000 or not math.isfinite(value):
        raise ValueError("Coordinate must be finite and within +/-100000")
    return value


def _validate(project, registry):
    if registry is None:
        return project
    from .documents import parse_project
    return parse_project(json.dumps(project, allow_nan=False), registry)


def _translate_wire_points(wire: dict, offset: Point) -> None:
    if offset != (0, 0):
        for point in wire.get("routingPoints", ()):
            point["x"] += offset[0]
            point["y"] += offset[1]


def add_component(project: dict, component: dict, registry: ComponentRegistry | None = None) -> dict:
    """@brief Add an independent component dict; upgrade edits to the current public schema."""
    if any(c["id"] == component["id"] for c in project["components"]):
        raise ValueError("Duplicate component ID")
    result = deepcopy(project)
    result["schemaVersion"] = "1.4.0"
    result["components"].append(deepcopy(component))
    return _validate(result, registry)


def delete_components(project: dict, component_ids) -> dict:
    """@brief Remove explicitly selected components and only their incident wires."""
    identities = {component_ids} if isinstance(component_ids, str) else set(component_ids)
    result = deepcopy(project)
    result["components"] = [c for c in result["components"] if c["id"] not in identities]
    result["wires"] = [w for w in result["wires"] if w["from"]["componentId"] not in identities and w["to"]["componentId"] not in identities]
    return result


def move_sheet(project: dict, sheet_id: str, offset: int) -> dict:
    """@brief Reorder a sheet without changing component or annotation membership.
    @param project Validated circuit before the change.
    @param sheet_id Stable ID of the sheet to move.
    @param offset Signed number of positions to move within the tab order.
    @return Edited circuit, or the input when the sheet or destination is unavailable.
    """
    sheets = project_sheets(project)
    index = next((i for i, sheet in enumerate(sheets) if sheet["id"] == sheet_id), -1)
    target = index + offset
    if index < 0 or not 0 <= target < len(sheets) or not offset:
        return project
    old_first = sheets[0]["id"]
    sheets.insert(target, sheets.pop(index))
    result = deepcopy(project)
    result["sheets"] = sheets
    if sheets[0]["id"] != old_first:
        for key in ("components", "images", "drawings"):
            for item in result.get(key, ()):
                item.setdefault("sheetId", old_first)
    return result


def remove_sheet(project: dict, sheet_id: str) -> dict:
    """@brief Delete one sheet and the components, wires, and annotations placed on it.
    @param project Validated circuit before the deletion.
    @param sheet_id Stable ID of the sheet to remove.
    @return Edited circuit, or the input when the sheet is absent or is the last sheet.
    """
    sheets = project_sheets(project)
    remaining = [sheet for sheet in sheets if sheet["id"] != sheet_id]
    if not remaining or len(remaining) == len(sheets):
        return project
    components = {part["id"] for part in project["components"] if component_sheet_id(part, project) == sheet_id}
    result = delete_components(project, components)
    result["sheets"] = remaining
    for key in ("images", "drawings"):
        if key in result:
            result[key] = [item for item in result[key] if component_sheet_id(item, project) != sheet_id]
    return result


def delete_wires(project: dict, wire_ids) -> dict:
    """@brief Remove selected wire IDs without modifying component terminals."""
    identities = {wire_ids} if isinstance(wire_ids, str) else set(wire_ids)
    result = deepcopy(project)
    result["wires"] = [w for w in result["wires"] if w["id"] not in identities]
    return result


def _set_no_connect_pins(component: dict, pins) -> None:
    pins = sorted(pins)
    if pins:
        component[NO_CONNECT_PINS] = pins
    else:
        component.pop(NO_CONNECT_PINS, None)


def toggle_no_connect(project: dict, endpoint: dict, registry: ComponentRegistry) -> dict:
    """@brief Add or remove a No Connect marker on a physical unwired pin.
    @param project Current circuit, which is left unchanged.
    @param endpoint Explicit component and terminal identifiers.
    @param registry Component definitions used to check terminal eligibility.
    @return Validated circuit with the updated annotation.
    """
    if not isinstance(endpoint, dict):
        raise ValueError("Choose a physical component pin for No Connect.")
    identity, pin_id = endpoint.get("componentId"), endpoint.get("pinId")
    index = next((index for index, part in enumerate(project["components"]) if part["id"] == identity), None)
    component = project["components"][index] if index is not None else None
    pin = next((pin for pin in registry.pins(component["kind"]) if pin["id"] == pin_id), None) if component else None
    if pin is None or not supports_no_connect(component["kind"], pin):
        raise ValueError("Choose a physical component pin for No Connect.")
    if any((identity, pin_id) == endpoint_key(wire[side]) for wire in project["wires"] for side in ("from", "to")):
        raise ValueError("A wired pin cannot have a No Connect marker.")
    result = deepcopy(project)
    current = set(component.get(NO_CONNECT_PINS, ()))
    _set_no_connect_pins(result["components"][index], current ^ {pin_id})
    return _validate(result, registry)


def connect(project: dict, from_endpoint: dict, to_endpoint: dict, registry: ComponentRegistry,
            color: str | None = None, label: str = "", *, routing: str | None = None,
            route: tuple[Point, ...] = (), routing_bias: float = .5) -> dict:
    """@brief Connect two named pins; shared pins branch, self and duplicate wires fail.
    @param color Optional hexadecimal override. None uses the schematic profile.
    @param route Optional full drawn polyline whose bends should be retained.
    @param routing_bias Offset for automatic bends when no drawn polyline is supplied.
    """
    if not has_endpoint(project, from_endpoint, registry) or not has_endpoint(project, to_endpoint, registry):
        raise ValueError("Connect to a defined component pin")
    a, b = endpoint_key(from_endpoint), endpoint_key(to_endpoint)
    if a == b:
        raise ValueError("A wire needs two distinct endpoints")
    for wire in project["wires"]:
        if {endpoint_key(wire["from"]), endpoint_key(wire["to"])} == {a, b}:
            raise ValueError("These pins are already connected by a wire")
    result = deepcopy(project)
    if from_endpoint["pinId"] in ("DEBUG", "CONSOLE") or to_endpoint["pinId"] in ("DEBUG", "CONSOLE"):
        result["schemaVersion"] = "1.4.0"
    wire = {"id": str(uuid4()), "from": deepcopy(from_endpoint), "to": deepcopy(to_endpoint), "label": label}
    set_wire_color(wire, color)
    if routing is not None:
        wire["routing"] = validate_wire_routing(routing)
    if route:
        _store_wire_route(wire, route)
    elif routing_bias != .5:
        wire["routingBias"] = routing_bias
    result["wires"].append(wire)
    connected_parts = {a[0], b[0]}
    for component in result["components"]:
        if NO_CONNECT_PINS in component and component["id"] in connected_parts:
            _set_no_connect_pins(component, (pin for pin in component[NO_CONNECT_PINS]
                                             if (component["id"], pin) not in (a, b)))
    return _validate(result, registry)


def clone_components(project: dict, component_ids, dx: float = 30, dy: float = 30) -> dict:
    """@brief Clone a selection and its internal wires with fresh IDs and caller-supplied offset."""
    identities = {component_ids} if isinstance(component_ids, str) else set(component_ids)
    _coordinate(dx)
    _coordinate(dy)
    result = deepcopy(project)
    mapping = {}
    for original in project["components"]:
        if original["id"] not in identities:
            continue
        cloned = deepcopy(original)
        mapping[original["id"]] = cloned["id"] = str(uuid4())
        cloned["position"] = {"x": _coordinate(cloned["position"]["x"] + dx), "y": _coordinate(cloned["position"]["y"] + dy)}
        result["components"].append(cloned)
    for original in project["wires"]:
        if original["from"]["componentId"] in mapping and original["to"]["componentId"] in mapping:
            cloned = deepcopy(original)
            cloned["id"] = str(uuid4())
            for side in ("from", "to"):
                cloned[side]["componentId"] = mapping[cloned[side]["componentId"]]
            _translate_wire_points(cloned, (dx, dy))
            result["wires"].append(cloned)
    if len(result["components"]) > 1000 or len(result["wires"]) > 5000:
        raise ValueError("Cloned selection exceeds component/wire limits")
    return result


def move_components(project: dict, positions: dict[str, dict], *,
                    wire_routes: dict[str, tuple[Point, ...]] | None = None) -> dict:
    """@brief Move components and commit any cleaned incident wire routes in the same edit.
    @param project Original circuit with its saved wire artwork.
    @param positions Component IDs and new positions in schematic coordinates.
    @param wire_routes Optional replacement polylines computed from the exact new terminal positions.
    @return Detached circuit with unchanged electrical endpoints.
    """
    result = deepcopy(project)
    offsets = {}
    for component in result["components"]:
        if component["id"] in positions:
            point = positions[component["id"]]
            x, y = _coordinate(point["x"]), _coordinate(point["y"])
            previous = component["position"]
            offsets[component["id"]] = (x - previous["x"], y - previous["y"])
            component["position"] = {"x": x, "y": y}
    for wire in result["wires"]:
        if wire_routes and (route := wire_routes.get(wire["id"])) is not None:
            _store_wire_route(wire, route)
        elif "routingPoints" in wire:
            first = offsets.get(wire["from"]["componentId"], (0, 0))
            second = offsets.get(wire["to"]["componentId"], (0, 0))
            _translate_wire_points(wire, common_wire_offset(first, second))
    return result


@dataclass(frozen=True)
class WirePoint:
    """@brief An explicit attachment on one selected wire and its displayed route."""

    wire_id: str
    position: Point
    route: tuple[Point, ...] = ()


def _store_wire_route(wire: dict, route: tuple[Point, ...]) -> None:
    wire.pop("routingBias", None)
    points = compact_wire_route(route)[1:-1]
    if points:
        wire["routingPoints"] = [{"x": x, "y": y} for x, y in points]
    else:
        wire.pop("routingPoints", None)


def set_wire_route(project: dict, wire_id: str, route: tuple[Point, ...], registry: ComponentRegistry) -> dict:
    """@brief Save one wire's displayed bends without changing either explicit terminal.
    @param route Ordered polyline from the live start terminal to the live end terminal.
    @return Validated detached circuit with the new artwork.
    """
    result = deepcopy(project)
    wire = next((wire for wire in result["wires"] if wire["id"] == wire_id), None)
    if wire is None:
        raise ValueError("The selected wire no longer exists")
    _store_wire_route(wire, route)
    return _validate(result, registry)


def _wire_endpoint_side(point: WirePoint) -> str | None:
    if point.route:
        for side, index in (("from", 0), ("to", -1)):
            if math.dist(point.position, point.route[index]) < 1e-7:
                return side
    return None


def _append_junction(project, position: Point, registry, sheet_id: str | None) -> dict:
    junction = registry.create("junction", *position)
    if "sheets" in project:
        junction["sheetId"] = sheet_id or project_sheets(project)[0]["id"]
    project["components"].append(junction)
    project["schemaVersion"] = "1.4.0"
    return {"componentId": junction["id"], "pinId": "J"}


def _attach_to_wire(project, point: WirePoint, registry, shared_endpoint=None) -> dict:
    """Split one wire in a detached project and return its attachment endpoint."""
    original = next((wire for wire in project["wires"] if wire["id"] == point.wire_id), None)
    if original is None:
        raise ValueError("The selected wire no longer exists")
    if point.route:
        first_route, second_route = split_wire_route(point.position, point.route)
        point = WirePoint(point.wire_id, first_route[-1], point.route)
        side = _wire_endpoint_side(point)
        if side is not None:
            return original[side]

    endpoint = shared_endpoint
    if endpoint is None:
        source = next(component for component in project["components"]
                      if component["id"] == original["from"]["componentId"])
        endpoint = _append_junction(project, point.position, registry, component_sheet_id(source, project))
    project["schemaVersion"] = "1.4.0"
    first = {**original, "to": endpoint}
    second = {**original, "from": endpoint, "id": str(uuid4())}
    if point.route:
        style = original.get("routing", DEFAULT_WIRE_ROUTING)
        for wire, section in ((first, first_route), (second, second_route)):
            if "routingPoints" in original:
                _store_wire_route(wire, section)
                continue
            bias = wire_route_bias(section, style)
            if math.isclose(bias, .5):
                wire.pop("routingBias", None)
            else:
                wire["routingBias"] = bias
    else:
        first.pop("routingPoints", None)
        second.pop("routingPoints", None)
    index = project["wires"].index(original)
    project["wires"][index:index + 1] = [first, second]
    return endpoint


def split_wire(project: dict, wire_id: str, x: float, y: float, registry: ComponentRegistry, *,
               route: tuple[Point, ...] = ()) -> dict:
    """@brief Insert a junction into one wire, retaining its drawn bends when supplied.
    @param route Visible route used to snap the junction and keep both original sections.
    """
    result = deepcopy(project)
    _attach_to_wire(result, WirePoint(wire_id, (x, y), route), registry)
    return _validate(result, registry)


def connect_wire_points(project: dict, source: dict | WirePoint | Point, target: dict | WirePoint | Point,
                        registry: ComponentRegistry, *, routing: str | None = None,
                        route: tuple[Point, ...] = (), routing_bias: float = .5, sheet_id: str | None = None) -> dict:
    """@brief Atomically connect pins, selected wire sections, or new junctions in open space.
    @param project Current circuit. It is unchanged even if validation fails.
    @param source Starting pin, point on a selected wire, or open position for a junction.
    @param target Ending pin, point on a selected wire, or open position for a junction.
    @param registry Component and pin definitions.
    @param routing Optional routing for the additional wire.
    @param route Optional full drawn polyline used to preserve the route's bends.
    @param routing_bias Offset for automatic bends when no drawn polyline is supplied.
    @param sheet_id Active sheet for new junctions in open space.
    @return Circuit with all needed junctions and the new electrical connection.
    """
    if isinstance(source, dict) and isinstance(target, dict):
        return connect(project, source, target, registry, routing=routing, route=route, routing_bias=routing_bias)
    if isinstance(source, tuple) and isinstance(target, tuple) and source == target:
        raise ValueError("A wire needs two distinct endpoints")
    same_position = False
    if isinstance(source, WirePoint) and isinstance(target, WirePoint):
        if source.wire_id == target.wire_id:
            raise ValueError("Choose a different wire for the branch")
        same_position = math.dist(source.position, target.position) < 1e-7
        if same_position and _wire_endpoint_side(target) is not None:
            source, target = target, source
    result = deepcopy(project)
    if isinstance(source, WirePoint):
        source = _attach_to_wire(result, source, registry)
    elif isinstance(source, tuple):
        source = _append_junction(result, source, registry, sheet_id)
    if isinstance(target, WirePoint):
        target = _attach_to_wire(result, target, registry, source if same_position else None)
    elif isinstance(target, tuple):
        target = _append_junction(result, target, registry, sheet_id)
    if same_position and endpoint_key(source) == endpoint_key(target):
        return _validate(result, registry)
    return connect(result, source, target, registry, routing=routing, route=route, routing_bias=routing_bias)


# Simple names support hosts with their own command/toolbar naming conventions.
clone = clone_components
delete = delete_components
move = move_components
add = add_component
