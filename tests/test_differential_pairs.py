"""Exercise named schematic pairs through physical pad assignment."""

from copy import deepcopy

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QLineEdit, QWidget

from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.ports import NET_LABEL_KIND
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan
from simulab_desktop.ui.canvas import CircuitScene
from simulab_desktop.ui.schematic_export import paper_schematic_sheet


def _endpoint(identity, pin="P"):
    return {"componentId": identity, "pinId": pin}


def _fixture():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    for identity, kind in (("left", "resistor"), ("right", "resistor"),
                           ("p", NET_LABEL_KIND), ("n", NET_LABEL_KIND)):
        part = registry.create(kind)
        part["id"] = identity
        if kind == NET_LABEL_KIND:
            part["properties"]["netName"] = f"USB_{identity.upper()}"
        project["components"].append(part)
    for identity in ("left", "right"):
        for pin, label in (("1", "p"), ("2", "n")):
            project = connect(project, _endpoint(identity, pin), _endpoint(label), registry)
    return project, registry


def _plan(project, registry):
    return {part["id"]: part for part in build_board_plan(project, registry, PcbProject("Pair"))["parts"]}


def test_distinct_complete_differential_pair_keeps_explicit_pcb_names():
    project, registry = _fixture()
    nets = {endpoint["componentId"]: net["id"] for net in build_nets(project, registry)
            for endpoint in net["endpoints"] if endpoint["componentId"] in {"p", "n"}}
    assert nets["p"] != nets["n"]
    footprints = _plan(project, registry)
    assert footprints.keys() == {"left", "right"}
    assert all(part["pads"] == {"1": "USB_P", "2": "USB_N"} for part in footprints.values())

    missing_pad = deepcopy(project)
    endpoint = _endpoint("right", "2")
    missing_pad["wires"] = [wire for wire in project["wires"] if endpoint not in (wire["from"], wire["to"])]
    assert _plan(missing_pad, registry)["left"]["pads"]["1"].startswith("SIM_")

    # Electrically incomplete labels don't relabel an existing unpaired signal.
    part = next(part for part in project["components"] if part["id"] == "n")
    part["properties"]["netName"] = "SENSE"
    footprints = _plan(project, registry)
    pads = footprints["left"]["pads"]
    assert pads == footprints["right"]["pads"]
    assert pads["1"].startswith("SIM_") and pads["2"].startswith("SIM_")


def test_shorting_pair_polarities_reports_the_conflicting_labels():
    project, registry = _fixture()
    project = connect(project, _endpoint("p"), _endpoint("n"), registry)
    with pytest.raises(ValueError, match="USB_P.*USB_N.*same"):
        _plan(project, registry)


def test_pair_placement_creates_two_editable_net_labels_on_the_chosen_sheet(qapp):
    from simulab_desktop.core.differential_pairs import place_differential_pair

    registry = create_registry()
    workspace = new_workspace(registry)
    circuit = workspace["circuit"]
    circuit["sheets"] = [
        {"id": "sheet-1", "name": "Controller", "width": 1200, "height": 800},
        {"id": "sheet-2", "name": "Device", "width": 1200, "height": 800},
    ]
    before = deepcopy(circuit)
    placed, identifiers = place_differential_pair(circuit, registry, " USB ", 190, 170, sheet_id="sheet-2")
    added = placed["components"]
    assert tuple(part["id"] for part in added) == identifiers
    assert len(set(identifiers)) == 2
    assert [part["kind"] for part in added] == [NET_LABEL_KIND, NET_LABEL_KIND]
    assert [part["properties"]["netName"] for part in added] == ["USB_P", "USB_N"]
    assert {part["sheetId"] for part in added} == {"sheet-2"}
    assert [part["position"] for part in added] == [{"x": 190, "y": 170}, {"x": 190, "y": 322}]
    assert not placed["wires"] and circuit == before
    assert parse_document(serialize_document({**workspace, "circuit": placed}, registry), registry)["circuit"] == placed

    scene = CircuitScene(registry)
    scene.set_project(placed)
    assert scene.set_sheet("sheet-2")
    with paper_schematic_sheet(scene, show_grid=False) as paper:
        positive, negative = (paper.parts[identity] for identity in identifiers)
        upper_value = positive.captions["valueOffset"]
        lower_legend = negative.captions["legendOffset"]
        assert upper_value.isVisible() and lower_legend.isVisible()
        assert upper_value.sceneBoundingRect().bottom() < lower_legend.sceneBoundingRect().top()


def test_pair_prompt_uses_selected_net_prefix_and_accepts_enter(qtbot):
    from simulab_desktop.ui.differential_pair_prompt import prompt_differential_pair

    parent = QWidget()
    qtbot.addWidget(parent)
    tracked = []

    def edit():
        prompt = QApplication.activeModalWidget()
        if prompt is None:
            return
        field = prompt.findChild(QLineEdit, "differential-pair-prefix")
        feedback = prompt.findChild(QLabel, "differential-pair-names")
        buttons = prompt.findChild(QDialogButtonBox)
        track = [field.text(), feedback.text()]
        field.clear()
        track.append(buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        field.setText("LVDS")
        track.append(feedback.text())
        tracked.extend(track)
        try:
            qtbot.keyClick(field, Qt.Key.Key_Return)
        finally:
            if prompt.isVisible():
                prompt.reject()

    QTimer.singleShot(10, edit)
    assert prompt_differential_pair(parent, initial="USB_N") == "LVDS"
    assert tracked == ["USB", "USB_P, USB_N", False, "LVDS_P, LVDS_N"]
