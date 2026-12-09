"""Exercise the named toolbox symbols through the schematic and projected nets."""

from PySide6.QtGui import QColor

from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.ports import implicit_rail_voltage
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan
from simulab_desktop.ui.canvas import CircuitScene
from simulab_desktop.ui.port_symbols import port_icon


def _endpoint(component_id, pin_id="P"):
    return {"componentId": component_id, "pinId": pin_id}


def test_toolbox_icons_have_distinct_artwork_and_one_wired_terminal(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = new_workspace(registry)["circuit"]
    kinds = ("power-ground", "power-earth", "power-analog-ground", "net-flag-right",
             "net-flag-left", "net-flag-bidirectional", "net-label")
    project["components"] = [registry.create(kind, 100 + index * 110, 100) for index, kind in enumerate(kinds)]
    scene.set_project(project)
    icons = []
    for part in project["components"]:
        item = scene.parts[part["id"]]
        pin, = item.pins.values()
        assert scene.attachment_at(pin.scenePos()) == _endpoint(part["id"])
        icon = port_icon(part["kind"], QColor("white")).pixmap(28, 18).toImage()
        assert any(icon.pixelColor(x, y).alpha() for x in range(icon.width()) for y in range(icon.height()))
        assert icon not in icons
        icons.append(icon)


def test_passive_grounds_are_distinct_in_simulation_and_named_markers_link_pcb_pads():
    registry = create_registry()
    workspace = new_workspace(registry)
    project = workspace["circuit"]
    project["sheets"] = [
        {"id": "sheet-1", "name": "Source", "width": 1200, "height": 800},
        {"id": "sheet-2", "name": "Load", "width": 1200, "height": 800},
    ]
    parts = (
        ("earth", "power-earth", "sheet-1"), ("analog", "power-analog-ground", "sheet-1"),
        ("ground", "power-ground", "sheet-1"), ("send", "net-flag-right", "sheet-1"),
        ("receive", "net-flag-left", "sheet-2"), ("label", "net-label", "sheet-2"),
        ("bidirectional", "net-flag-bidirectional", "sheet-2"),
        ("source", "resistor", "sheet-1"), ("load", "resistor", "sheet-2"),
    )
    for identity, kind, sheet_id in parts:
        part = registry.create(kind)
        part.update(id=identity, sheetId=sheet_id)
        if identity in {"send", "receive", "label", "bidirectional"}:
            part["properties"]["netName"] = "Sense"
        project["components"].append(part)
    symbol_parts = {part["id"]: part for part in project["components"]}
    assert symbol_parts["earth"]["properties"]["netName"] == "PE"
    assert symbol_parts["analog"]["properties"]["netName"] == "AGND"
    assert implicit_rail_voltage(symbol_parts["earth"]) is None
    assert implicit_rail_voltage(symbol_parts["analog"]) is None
    project = connect(project, _endpoint("source", "1"), _endpoint("send"), registry)
    project = connect(project, _endpoint("load", "1"), _endpoint("receive"), registry)
    workspace["circuit"] = project
    reopened = parse_document(serialize_document(workspace, registry), registry)["circuit"]
    assert reopened == project

    nets = [{pin["componentId"] for pin in net["endpoints"]} for net in build_nets(reopened, registry)]
    assert {"source", "load", "send", "receive", "label", "bidirectional"} in nets
    assert all({identity} in nets for identity in ("earth", "analog", "ground"))
    engine = registry.engine_project(reopened)
    assert engine["desktopDevices"] == [{"id": "ground", "kind": "named-power-rail", "voltage": 0}]

    plan = build_board_plan(reopened, registry, PcbProject("Named markers"))
    footprints = {part["id"]: part for part in plan["parts"]}
    assert set(footprints) == {"source", "load"}
    assert footprints["source"]["pads"]["1"] == footprints["load"]["pads"]["1"]
