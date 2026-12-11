"""Verify sheet persistence and real electrical paths through named ports."""

from copy import deepcopy
import json

import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import SCHEMAS, new_workspace, parse_document, parse_project, serialize_document
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan
from test_runtime import Bridge


@pytest.fixture
def registry():
    return create_registry()


def _sheets():
    return [
        {"id": "sheet-1", "name": "Controller", "width": 1200, "height": 800},
        {"id": "sheet-2", "name": "Devices", "width": 1400, "height": 1000},
    ]


def _part(project, registry, kind, identity, *, sheet=None, name=None):
    part = registry.create(kind, 40, 60)
    part["id"] = identity
    if sheet is not None:
        part["sheetId"] = sheet
    if name is not None:
        part["properties"]["netName"] = name
    project["components"].append(part)


def _pin(component, pin):
    return {"componentId": component, "pinId": pin}


def test_legacy_workspace_and_sheet_roundtrip(registry):
    from simulab_desktop.core.sheets import component_sheet_id, project_sheets

    workspace = new_workspace(registry)
    project = workspace["circuit"]
    _part(project, registry, "uno", "board")
    assert "sheets" not in project and "sheetId" not in project["components"][0]
    assert project_sheets(project)[0]["id"] == "sheet-1"
    assert component_sheet_id(project["components"][0], project) == "sheet-1"
    assert parse_document(serialize_document(workspace, registry), registry) == workspace

    project["sheets"] = _sheets()
    _part(project, registry, "resistor", "resistor", sheet="sheet-2")
    assert component_sheet_id(project["components"][1], project) == "sheet-2"
    assert parse_document(serialize_document(workspace, registry), registry) == workspace

    project["components"][1]["sheetId"] = None
    with pytest.raises(ValueError, match="identifier"):
        serialize_document(workspace, registry)
    project["components"][1]["sheetId"] = "unknown"
    with pytest.raises(ValueError, match="unknown sheet"):
        serialize_document(workspace, registry)
    project["sheets"][1]["id"] = "sheet-1"
    with pytest.raises(ValueError, match="Duplicate sheet ID"):
        serialize_document(workspace, registry)


def test_page_setup_and_title_block_roundtrip(registry):
    workspace = new_workspace(registry)
    sheet = {
        "id": "sheet-1", "name": "Control", "width": 4752, "height": 3360,
        "paperSize": "A4", "orientation": "landscape", "showTitleBlock": False,
        "titleBlock": {
            "project": "Pump controls", "title": "Logic", "author": "M. Patel",
            "date": "2026-12-08", "revision": "A", "number": "SCH-001",
            "organization": "Controls",
        },
    }
    workspace["circuit"]["sheets"] = [sheet]
    assert parse_document(serialize_document(workspace, registry), registry) == workspace
    sheet["showTitleBlock"] = "False"
    with pytest.raises(ValueError, match="title block visibility"):
        serialize_document(workspace, registry)


def test_sheet_border_visibility_and_inset_are_validated_per_sheet(registry):
    workspace = new_workspace(registry)
    first, second = _sheets()
    first.update(showBorder=False, borderInsetMm=7.25)
    second.update(showBorder=True, borderInsetMm=0)
    workspace["circuit"]["sheets"] = [first, second]
    assert parse_document(serialize_document(workspace, registry), registry) == workspace
    assert "sheets" not in registry.browser_project(workspace["circuit"])
    assert "sheets" not in registry.engine_project(workspace["circuit"])

    first["showBorder"] = "False"
    with pytest.raises(ValueError, match="border visibility"):
        serialize_document(workspace, registry)
    first["showBorder"] = True
    for inset in (True, -0.1, 100):
        first["borderInsetMm"] = inset
        with pytest.raises(ValueError, match="border inset"):
            serialize_document(workspace, registry)


def test_cross_sheet_wires_rejected_and_split_stays_on_its_sheet(registry):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    _part(project, registry, "uno", "board")
    _part(project, registry, "led", "led", sheet="sheet-2")
    _part(project, registry, "resistor", "resistor", sheet="sheet-2")
    with pytest.raises(ValueError, match="Use named ports"):
        editing.connect(project, _pin("board", "D13"), _pin("led", "A"), registry)
    wired = editing.connect(project, _pin("led", "A"), _pin("resistor", "1"), registry)
    split = editing.split_wire(wired, wired["wires"][0]["id"], 60, 60, registry)
    junction = split["components"][-1]
    assert junction["kind"] == "junction" and junction["sheetId"] == "sheet-2"
    wired["components"][1]["sheetId"] = "sheet-1"
    with pytest.raises(ValueError, match="Use named ports"):
        parse_project(json.dumps(wired), registry)


def test_wire_crossing_on_one_sheet_preserves_independent_electrical_nets(registry):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    for identity, x, y in [("top-left", 40, 60), ("bottom-right", 400, 420),
                           ("bottom-left", 40, 420), ("top-right", 400, 60)]:
        _part(project, registry, "junction", identity, sheet="sheet-2")
        project["components"][-1]["position"].update(x=x, y=y)
    project = editing.connect(project, _pin("top-left", "J"), _pin("bottom-right", "J"), registry)
    project = editing.connect(project, _pin("bottom-left", "J"), _pin("top-right", "J"), registry)
    assert len(build_nets(parse_project(json.dumps(project), registry), registry)) == 2
    assert len(build_nets(registry.browser_project(project), registry)) == 2


def test_named_ports_connect_same_sheet_and_other_sheets_without_merging_unnamed(registry):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    for kind, identity, sheet, name in [
        ("input-port", "receiver", "sheet-2", "DATA"),
        ("output-port", "sender", "sheet-1", " DATA "),
        ("bidirectional-port", "branch", "sheet-1", "DATA"),
        ("bidirectional-port", "case", "sheet-2", "data"),
        ("input-port", "unnamed", "sheet-2", ""),
        ("output-port", "blank", "sheet-1", "   "),
    ]:
        _part(project, registry, kind, identity, sheet=sheet, name=name)
    validated = parse_project(json.dumps(project), registry)
    groups = {frozenset(pin["componentId"] for pin in net["endpoints"]) for net in build_nets(validated, registry)}
    assert groups == {frozenset(pins) for pins in [("receiver", "sender", "branch"), ("case",), ("unnamed",), ("blank",)]}
    assert registry.get("input-port")["defaultProperties"]["netName"] == ""
    assert "input-port" not in registry.builtin_definitions
    project["components"][0]["properties"] = {}
    assert parse_project(json.dumps(project), registry)["components"][0]["properties"] == {"netName": ""}
    project["components"][0]["properties"]["netName"] = False
    with pytest.raises(ValueError, match="port net name"):
        parse_project(json.dumps(project), registry)


@pytest.mark.parametrize("schema", SCHEMAS)
def test_browser_projection_preserves_supported_legacy_version(registry, schema):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    project["schemaVersion"] = schema
    _part(project, registry, "uno", "board")
    _part(project, registry, "input-port", "port", name="DATA")
    project = editing.connect(project, _pin("board", "D2"), _pin("port", "P"), registry)
    mapped = registry.browser_project(project)
    assert mapped["schemaVersion"] == schema
    assert {component["kind"] for component in mapped["components"]} == {"uno", "junction"}
    assert parse_project(json.dumps(mapped), registry) == mapped


def test_browser_projection_keeps_valid_wires_and_ports_transfer_to_pcb(registry):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    _part(project, registry, "resistor", "left")
    _part(project, registry, "resistor", "right", sheet="sheet-2")
    _part(project, registry, "output-port", "sender", name="SENSE")
    _part(project, registry, "input-port", "receiver", sheet="sheet-2", name="SENSE")
    project = editing.connect(project, _pin("left", "1"), _pin("sender", "P"), registry)
    project = editing.connect(project, _pin("receiver", "P"), _pin("right", "1"), registry)
    snapshot = deepcopy(project)
    mapped = registry.browser_project(project)
    parts = {part["id"]: part for part in mapped["components"]}
    assert "sheets" not in mapped and all("sheetId" not in part for part in parts.values())
    assert {part["kind"] for part in parts.values()} == {"resistor", "junction"}
    assert parts["left"]["position"]["x"] < parts["right"]["position"]["x"]
    assert parse_project(json.dumps(mapped), registry) == mapped
    assert project == snapshot
    plan = build_board_plan(project, registry, PcbProject("Two sheets"))
    footprints = {part["id"]: part for part in plan["parts"]}
    assert footprints.keys() == {"left", "right"}
    assert footprints["left"]["pads"]["1"] == footprints["right"]["pads"]["1"]


def test_real_firmware_reads_input_through_named_ports(registry):
    project = new_workspace(registry)["circuit"]
    project["sheets"] = _sheets()
    _part(project, registry, "uno", "board")
    _part(project, registry, "switch", "button", sheet="sheet-2")
    for name in ("INPUT", "GROUND"):
        _part(project, registry, "bidirectional-port", f"{name}-board", name=name)
        _part(project, registry, "bidirectional-port", f"{name}-switch", sheet="sheet-2", name=name)
    for component, pin, port in [("board", "D2", "INPUT-board"), ("board", "GND", "GROUND-board"),
                                 ("button", "1", "INPUT-switch"), ("button", "2", "GROUND-switch")]:
        project = editing.connect(project, _pin(component, pin), _pin(port, "P"), registry)

    bridge = Bridge()
    try:
        loaded = bridge.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert loaded["type"] == "snapshot", loaded
        for pressed, expected in [(True, 0), (False, 1)]:
            change = bridge.command("device", componentId="button", properties={"pressed": pressed})
            assert change["type"] == "snapshot", change
            reply = bridge.command("run", cycles=20000)
            assert reply["snapshot"]["gpio"]["D11"] == expected
    finally:
        bridge.close()
