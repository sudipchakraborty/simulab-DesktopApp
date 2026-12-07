"""Verify native variants through document persistence and the genuine MCU engine."""

import json

import pytest

from simulab_desktop.core.documents import new_workspace, parse_document, parse_project, serialize_document
from simulab_desktop.core.registry import create_registry
from test_runtime import Bridge


def _build(registry, kinds, links):
    workspace = new_workspace(registry)
    project = workspace["circuit"]
    for identity, kind in kinds.items():
        part = registry.create(kind)
        part["id"] = identity
        project["components"].append(part)
    for index, (part_a, pin_a, part_b, pin_b) in enumerate(links):
        project["wires"].append({
            "id": f"wire-{index}", "from": {"componentId": part_a, "pinId": pin_a},
            "to": {"componentId": part_b, "pinId": pin_b}, "color": "#ffffff", "label": "",
        })
    return workspace


def test_variant_aliases_are_portable_and_native_workspace_keeps_kinds():
    registry = create_registry()
    aliases = {
        "led-red": "led", "led-blue": "led", "led-green": "led", "led-orange": "led",
        "resistor-rectangle": "resistor", "resistor-zigzag": "resistor",
        "switch-spst": "switch", "switch-toggle": "switch", "switch-push-to-on": "switch",
        "relay-spdt": "electromagnetic-switch", "relay-spst-12v": "electromagnetic-switch",
    }
    workspace = _build(registry, {kind: kind for kind in aliases}, [])
    for kind in ("led-red", "ws2812", "ir-emitter", "ir-detector"):
        assert registry.category(kind) == "Optoelectronics"
    for kind in ("relay", "relay-spdt", "relay-dpdt", "relay-spst-12v"):
        assert registry.category(kind) == "Relays"
    resistor = next(part for part in workspace["circuit"]["components"] if part["kind"] == "resistor-rectangle")
    assert isinstance(resistor["properties"]["resistanceOhms"], float)
    resistor["properties"]["resistanceOhms"] = 0.1
    assert parse_document(serialize_document(workspace, registry), registry) == workspace
    exported = registry.browser_project(workspace["circuit"])
    assert {part["id"]: part["kind"] for part in exported["components"]} == aliases
    colors = [part["properties"]["color"] for part in exported["components"] if part["kind"] == "led"]
    assert len(set(colors)) == 4
    assert next(part for part in exported["components"] if part["id"] == resistor["id"])["properties"]["resistanceOhms"] == 0.1


def test_desktop_only_features_report_browser_limit():
    registry = create_registry()
    project = _build(registry, {"relay": "relay-dpdt", "source": "dc-supply"}, [])["circuit"]
    with pytest.raises(ValueError, match="Browser export.*DPDT"):
        registry.browser_project(project)
    project["components"][1]["properties"]["voltage"] = 0
    with pytest.raises(ValueError, match="voltage"):
        parse_project(json.dumps(project), registry)


def test_momentary_switch_persists_released_and_rejects_malformed_pressed_state():
    registry = create_registry()
    project = _build(registry, {"button": "switch-push-to-on"}, [])["circuit"]
    props = project["components"][0]["properties"]
    props["pressed"] = True
    assert registry.engine_project(project)["components"][0]["properties"] == {"pressed": False}
    assert parse_project(json.dumps(project), registry)["components"][0]["properties"] == {"pressed": False}
    props["pressed"] = "true"
    with pytest.raises(ValueError, match="pressed"):
        parse_project(json.dumps(project), registry)


def test_projected_spst_controls_report_their_live_state():
    registry = create_registry()
    project = _build(registry, {"mcu": "uno", "toggle": "switch-toggle", "button": "switch-push-to-on",
                                "tactile": "tactile-switch"}, [
        ("mcu", "D2", "button", "1"), ("mcu", "GND", "button", "2"),
    ])["circuit"]
    bridge = Bridge()
    try:
        loaded = bridge.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert loaded["type"] == "snapshot", loaded
        for identity in ("toggle", "button", "tactile"):
            assert loaded["projection"]["components"][identity]["values"]["pressed"] is False
            for pressed in (True, False):
                reply = bridge.command("device", componentId=identity, properties={"pressed": pressed})
                assert reply["type"] == "snapshot", reply
                assert reply["projection"]["components"][identity]["values"]["pressed"] is pressed
                if identity == "button":
                    reply = bridge.command("run", cycles=2_000)
                    assert reply["snapshot"]["gpio"]["D11"] == (0 if pressed else 1)
    finally:
        bridge.close()


def test_dpdt_switch_changes_both_poles_on_one_live_firmware_session():
    registry = create_registry()
    project = _build(registry, {"mcu": "uno", "switch": "switch-dpdt", "led": "led-blue"}, [
        ("mcu", "D2", "switch", "COM1"),
        ("mcu", "GND", "switch", "NO1"),
        ("mcu", "5V", "switch", "NC1"),
        ("led", "A", "switch", "COM2"),
        ("mcu", "5V", "switch", "NO2"),
        ("mcu", "GND", "switch", "NC2"),
        ("led", "K", "mcu", "GND"),
    ])["circuit"]
    bridge = Bridge()
    try:
        reply = bridge.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert reply["type"] == "snapshot", reply
        for pressed, expected, lit in ((False, 1, False), (True, 0, True), (False, 1, False)):
            changed = bridge.command("device", componentId="switch", properties={"pressed": pressed})
            assert changed["type"] == "snapshot", changed
            observed = bridge.command("run", cycles=20_000)
            assert observed["snapshot"]["gpio"]["D11"] == expected
            assert observed["projection"]["ledStates"]["led"] is lit
    finally:
        bridge.close()


def test_dpdt_relay_switches_both_loads_and_reports_one_coil():
    registry = create_registry()
    project = _build(registry, {"mcu": "uno", "relay": "relay-dpdt", "led": "led-green", "source": "dc-supply"}, [
        ("source", "POS", "relay", "COIL_POS"),
        ("source", "NEG", "relay", "COIL_NEG"),
        ("mcu", "D2", "relay", "COM1"),
        ("mcu", "GND", "relay", "NO1"),
        ("mcu", "5V", "relay", "NC1"),
        ("led", "A", "relay", "COM2"),
        ("mcu", "5V", "relay", "NO2"),
        ("mcu", "GND", "relay", "NC2"),
        ("led", "K", "mcu", "GND"),
    ])["circuit"]
    project["components"][1]["properties"]["delayUs"] = 500
    project["components"][3]["properties"]["voltage"] = 5
    bridge = Bridge()
    try:
        reply = bridge.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert reply["type"] == "snapshot", reply
        assert reply["projection"]["components"]["relay"]["contacts"] == [["COM1", "NC1"], ["COM2", "NC2"]]
        reply = bridge.command("run", cycles=20_000)
        relay = reply["projection"]["components"]["relay"]
        assert relay["contacts"] == [["COM1", "NO1"], ["COM2", "NO2"]]
        assert relay["values"]["coilCurrentA"] == pytest.approx(5 / 50)
        assert reply["projection"]["ledStates"]["led"] is True
        assert reply["snapshot"]["gpio"]["D11"] == 0
    finally:
        bridge.close()


@pytest.mark.parametrize(("voltage", "energized"), [(5, False), (12, True)])
def test_12v_relay_uses_available_coil_voltage_and_isolates_digital_load(voltage, energized):
    registry = create_registry()
    project = _build(registry, {"mcu": "uno", "relay": "relay-spst-12v", "source": "dc-supply"}, [
        ("source", "POS", "relay", "COIL_POS"),
        ("source", "NEG", "relay", "COIL_NEG"),
        ("mcu", "D2", "relay", "COM"),
        ("mcu", "GND", "relay", "NO"),
    ])["circuit"]
    project["components"][1]["properties"]["delayUs"] = 500
    project["components"][2]["properties"]["voltage"] = voltage
    bridge = Bridge()
    try:
        reply = bridge.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert reply["type"] == "snapshot", reply
        assert reply["projection"]["components"]["relay"]["contacts"] == []
        reply = bridge.command("run", cycles=20_000)
        relay = reply["projection"]["components"]["relay"]
        assert relay["values"]["energized"] is energized
        assert relay["contacts"] == ([["COM", "NO"]] if energized else [])
        assert reply["snapshot"]["gpio"]["D11"] == (0 if energized else 1)
    finally:
        bridge.close()
