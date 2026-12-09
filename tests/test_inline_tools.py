"""Check native short links and non-loading probes through real circuit consumers."""

from copy import deepcopy
import json

import pytest
from PySide6.QtGui import QImage, QPainter

from simulab_desktop.core.documents import new_workspace, parse_document, parse_project, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.oscilloscope import Probe, available_probes
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan
from simulab_desktop.ui.canvas import CircuitScene
from test_runtime import Bridge


def _circuit(registry, kinds, wires):
    workspace = new_workspace(registry)
    project = workspace["circuit"]
    for index, (identity, kind) in enumerate(kinds.items()):
        part = registry.create(kind, 160 * index, 100)
        part["id"] = identity
        project["components"].append(part)
    for a, ap, b, bp in wires:
        project = connect(project, {"componentId": a, "pinId": ap}, {"componentId": b, "pinId": bp}, registry)
    workspace["circuit"] = project
    return workspace


@pytest.fixture
def divider():
    registry = create_registry()
    workspace = _circuit(registry, {
        "rail": "power-5v", "ground": "power-ground", "first": "resistor", "second": "resistor",
        "link": "short-link", "probe": "voltage-probe", "floating": "voltage-probe",
    }, [
        ("rail", "P", "first", "1"), ("first", "2", "link", "1"), ("link", "2", "second", "1"),
        ("second", "2", "ground", "P"), ("second", "1", "probe", "P"),
    ])
    return registry, workspace


def test_short_link_preserves_nets_without_a_physical_part_or_browser_dependency(divider):
    registry, workspace = divider
    project = workspace["circuit"]
    before = deepcopy(project)
    assert parse_document(serialize_document(workspace, registry), registry) == workspace
    members = [{"componentId": "link", "pinId": pin} for pin in ("1", "2")]
    assert any(all(member in net["endpoints"] for member in members) for net in build_nets(project, registry))
    physical = {part["id"]: part for part in build_board_plan(project, registry, PcbProject("Divider"))["parts"]}
    assert {"first", "second"} <= physical.keys()
    assert not {"link", "probe", "floating"} & physical.keys()
    assert physical["first"]["pads"]["2"] == physical["second"]["pads"]["1"]

    # Redundant explicit wiring of the link must not produce duplicate or self-loop engine wires.
    duplicate = connect(project, {"componentId": "first", "pinId": "2"}, members[1], registry)
    duplicate = connect(duplicate, *members, registry)
    portable = registry.browser_project(duplicate)
    assert portable == parse_project(json.dumps(portable), registry)
    assert len(portable["wires"]) == len(project["wires"])
    assert all(part["kind"] == "junction" for part in portable["components"] if part["id"] in {"link", "probe"})
    expanded = registry.engine_project(project)
    choices = [probe for _, probe in available_probes(project, expanded, registry.pins)]
    assert choices.count(Probe("terminal", "J", "link")) == 2
    assert Probe("terminal", "J", "probe") in choices
    assert project == before


def test_voltage_probe_reports_solver_voltage_and_leaves_floating_unknown(divider, qapp):
    registry, workspace = divider
    project = workspace["circuit"]
    bridge = Bridge()
    try:
        reply = bridge.command("solve-dc", project=registry.engine_project(project))
        assert reply["type"] == "dc-snapshot", reply
    finally:
        bridge.close()

    values = reply["projection"]["components"]
    assert values["probe"]["values"]["voltageV"] == pytest.approx(2.5)
    assert values["floating"]["values"]["voltageV"] is None
    assert not reply["projection"]["issues"]

    class TextPainter(QPainter):
        def __init__(self, device):
            super().__init__(device)
            self.labels = []

        def drawText(self, rect, flags, text):
            self.labels.append(text)
            return super().drawText(rect, flags, text)

    scene = CircuitScene(registry)
    scene.set_project(project)
    scene.apply_projection(reply["projection"])
    image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
    painter = TextPainter(image)
    try:
        scene.parts["probe"].paint(painter, None)
        scene.parts["floating"].paint(painter, None)
        assert painter.labels == ["2.5 V", "— V"]
    finally:
        painter.end()


def test_voltage_probe_reads_actual_uno_firmware_output():
    registry = create_registry()
    project = _circuit(registry, {"board": "uno", "probe": "voltage-probe", "link": "short-link"}, [
        ("board", "D13", "link", "1"), ("link", "2", "probe", "P"),
    ])["circuit"]
    bridge = Bridge()
    try:
        loaded = bridge.load(project=registry.engine_project(project))
        assert loaded["type"] == "snapshot", loaded
        for cycles, level, voltage in ((5_000_000, 1, 5.0), (4_000_000, 0, 0.0)):
            reply = bridge.command("run", cycles=cycles)
            assert reply["type"] == "snapshot", reply
            assert reply["snapshot"]["gpio"]["D13"] == level
            assert reply["projection"]["components"]["probe"]["values"]["voltageV"] == pytest.approx(voltage)
    finally:
        bridge.close()
