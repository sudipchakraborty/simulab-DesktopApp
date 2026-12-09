"""Verify that Desktop execution and live DC both honor schematic exclusions."""

from copy import deepcopy

import pytest

from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    desktop = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(desktop, before_close_func=lambda widget: setattr(widget, "dirty", False))
    desktop.show()
    desktop.code_window.hide()
    errors = []
    monkeypatch.setattr(desktop, "_error", errors.append)
    yield desktop
    assert not errors


def _change_properties(window, component_id, **properties):
    part = next(part for part in window.project["components"] if part["id"] == component_id)
    updated = deepcopy(part)
    updated["properties"].update(properties)
    window._edit_component(updated)


def _wire_parts(window, connections):
    project = window.project
    for source, source_pin, destination, destination_pin in connections:
        project = connect(project, {"componentId": source["id"], "pinId": source_pin},
                          {"componentId": destination["id"], "pinId": destination_pin}, window.registry)
    window.commit_project(project)


def test_excluding_a_wired_switch_changes_real_uno_input(window, qtbot, monkeypatch):
    window.place_component("uno", 80, 100)
    window.place_component("resistor", 310, 140)
    window.place_component("switch-toggle", 480, 200)
    window.place_component("uno", 700, 100)
    uno, pullup, switch, spare = window.project["components"]
    _change_properties(window, pullup["id"], resistanceOhms=10_000)
    _change_properties(window, switch["id"], pressed=True)
    _change_properties(window, spare["id"], excludeFromSimulation=True)
    _wire_parts(window, ((uno, "D2", pullup, "1"), (uno, "5V", pullup, "2"),
                         (uno, "D2", switch, "1"), (uno, "GND", switch, "2")))
    assert window._controller_targets() == {uno["id"]: "uno"}

    firmware = resource_path("firmware", "input-mirror.hex").read_bytes()
    snapshots = []
    window.runtime.message.connect(lambda reply: snapshots.append(reply) if reply.get("type") == "snapshot" else None)

    def run_to_input(expected, *, switch_present):
        snapshots.clear()
        window._load_image(firmware, "hex", "manual", "input-mirror.hex")
        qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=10_000)
        # Execute enough real AVR cycles to sample the input independently of the live frame rate.
        request = window.runtime.send("run", cycles=2_000)

        def observed():
            if window.runtime_state != "running" or not snapshots or snapshots[-1]["id"] != request:
                return False
            reply = snapshots[-1]
            return (reply["snapshot"]["gpio"].get("D11") == expected
                    and (switch["id"] in reply["projection"]["components"]) == switch_present)

        qtbot.waitUntil(observed, timeout=10_000)

    run_to_input(0, switch_present=True)

    _change_properties(window, switch["id"], excludeFromSimulation=True)
    assert window.runtime_state == "unloaded"
    assert switch["id"] in window.scene.parts
    assert len(window.project["wires"]) == 4

    run_to_input(1, switch_present=False)
    before = window.runtime.session
    commands = []
    send = window.runtime.send

    def watch(command, **payload):
        commands.append((command, payload))
        return send(command, **payload)

    monkeypatch.setattr(window.runtime, "send", watch)
    window._toggle_device(switch["id"], False)
    assert not any(command == "device" for command, _ in commands)
    assert window.runtime.session == before

    _change_properties(window, switch["id"], excludeFromSimulation=False)
    run_to_input(0, switch_present=True)


def test_live_dc_uses_enabled_supply_and_skips_disabled_controller(window, qtbot, monkeypatch):
    window.place_component("dc-supply", 80, 160)
    window.place_component("voltmeter", 420, 160)
    window.place_component("uno", 720, 160)
    supply, meter, uno = window.project["components"]
    _change_properties(window, supply["id"], voltage=5)
    _change_properties(window, uno["id"], excludeFromSimulation=True)
    _wire_parts(window, ((supply, "POS", meter, "POS"), (supply, "NEG", meter, "NEG")))
    qtbot.waitUntil(lambda: window.state_label.text() == "Live DC", timeout=10_000)
    assert window.scene.parts[meter["id"]].state["values"]["voltageV"] == pytest.approx(5)
    assert not window.scene.parts[uno["id"]].state
    assert window._has_bench()

    _change_properties(window, supply["id"], excludeFromSimulation=True)
    assert not window._has_standalone_supply()
    assert not window.scene.parts[meter["id"]].state

    _change_properties(window, meter["id"], excludeFromSimulation=True)
    assert not window._has_bench()
    monkeypatch.setattr(window, "build_code", lambda *_: pytest.fail("Started firmware with all components excluded"))
    window.run_code()
    assert window.runtime_owner is None
