"""@brief Verify the shipped Arduino collection's packaging and PCB handoff."""

from hashlib import sha256
import json
import re

import pytest

from simulab_desktop.core.registry import create_registry
from simulab_desktop.examples import available_examples
from simulab_desktop.pcb.project import board_path_for, build_board_plan, load_pcb_project
from test_runtime import Bridge


def test_shipped_arduino_examples_have_code_schematics_and_documents():
    registry = create_registry()
    projects, warnings = available_examples()
    assert not warnings
    lessons = [project for project in projects if project.identifier.startswith("arduino-")]
    assert len(lessons) == 81
    assert len({project.category for project in lessons}) == 11
    assert sum(project.availability == "simulation" for project in lessons) == 69
    assert sum(project.availability == "hardware-required" for project in lessons) == 12
    assert sum(project.pcb is not None for project in lessons) == 57
    for project in lessons:
        folder = project.workspace.parent.parent
        documents = folder / "documents"
        assert folder.name == project.title
        assert (folder / "code" / f"{project.title}.ino").is_file()
        assert (documents / "README.md").is_file()
        schematic = (documents / "Schematic.pdf").read_bytes()
        assert schematic.startswith(b"%PDF-")
        dimensions = re.search(rb"/MediaBox\s*\[0 0 ([\d.]+) ([\d.]+)\]", schematic)
        assert dimensions is not None, project.title
        assert all(50 <= float(value) < 1000 for value in dimensions.groups()), project.title
        workspace = project.load_workspace(registry).document
        assert workspace["files"] and workspace["circuit"]["name"] == project.title
        if project.pcb is not None:
            pcb = load_pcb_project(project.pcb)
            assert build_board_plan(workspace["circuit"], registry, pcb)["parts"], project.title
        if project.category == "09.USB":
            assert project.availability == "hardware-required" and not workspace["circuit"]["components"]
        if project.availability == "simulation":
            compiled_image = project.compiled_image(workspace)
            assert compiled_image is not None, project.title
            firmware, image_format = compiled_image
            assert image_format == "hex", project.title
            provenance = json.loads((documents / "firmware-build.json").read_text(encoding="utf-8"))
            assert sha256(firmware).hexdigest() == provenance["firmwareSha256"], project.title
        else:
            assert project.firmware is None, project.title


@pytest.mark.parametrize(("name", "part_count"), [("blink", 4), ("fade", 3)])
def test_reference_board_and_fabrication_set_match_the_library_project(name, part_count):
    registry = create_registry()
    projects, _warnings = available_examples()
    example = next(project for project in projects if project.identifier == f"arduino-{name}")
    document = example.load_workspace(registry).document
    assert example.pcb is not None
    project = load_pcb_project(example.pcb)
    plan = build_board_plan(document["circuit"], registry, project)
    assert len(plan["parts"]) == part_count
    assert board_path_for(example.pcb).is_file()
    outputs = example.pcb.parent.parent / "documents" / "gerber"
    assert len(list(outputs.glob("*.gbr"))) == 9
    assert any(path.stat().st_size > 0 for path in outputs.glob("*.drl"))


def test_potentiometer_projects_two_resistive_sections_for_the_avr_solver():
    registry = create_registry()
    part = registry.create("potentiometer", 0, 0)
    part["properties"]["wiperPercent"] = 25
    circuit = {"schemaVersion": "1.4.0", "name": "Potentiometer", "components": [part], "wires": []}
    projected = registry.engine_project(circuit)
    assert len(projected["wires"]) == 4
    sections = {item["properties"]["nativeWiperEnd"]: item["properties"]["resistanceOhms"]
                for item in projected["components"] if item["kind"] == "resistor"}
    assert sections == {1: 2500, 3: 7500}


def test_hacking_buttons_firmware_closes_and_reopens_the_isolated_output():
    registry = create_registry()
    projects, _warnings = available_examples()
    example = next(project for project in projects if project.title == "p15_HackingButtons")
    document = example.load_workspace(registry).document
    firmware, _format = example.compiled_image(document)
    circuit = registry.engine_project(document["circuit"])

    bridge = Bridge()
    try:
        loaded = bridge.command("load", target="uno", project=circuit, hex=firmware.decode("ascii"))
        assert loaded["type"] == "snapshot", loaded
        active = bridge.command("run", cycles=64_000)["projection"]
        assert active["components"]["opto"]["contacts"] == [["C", "E"]]
        assert active["ledStates"]["indicator"] is True
        released = bridge.command("run", cycles=400_000)["projection"]
        assert released["components"]["opto"]["contacts"] == []
        assert released["ledStates"]["indicator"] is not True
        assert released["components"]["opto"]["values"]["channels"]["G"]["lit"] is True
    finally:
        bridge.close()
