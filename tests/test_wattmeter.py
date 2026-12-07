"""Exercise instantaneous wattmeter readings through the real circuit engine."""

import pytest

from simulab_desktop.core.registry import create_registry
from test_runtime import Bridge, circuit, wire


@pytest.mark.parametrize("sense_polarity", [1, -1, None])
def test_wattmeter_measures_signed_load_power_and_reports_unconnected_sense(sense_polarity):
    registry = create_registry()
    supply = registry.create("dc-supply")
    wattmeter = registry.create("wattmeter")
    load = registry.create("resistor")
    load["properties"]["resistanceOhms"] = 120
    polarity = ("V_NEG", "V_POS") if sense_polarity == -1 else ("V_POS", "V_NEG")
    links = [wire("input", supply["id"], "POS", wattmeter["id"], "I_POS"),
             wire("series", wattmeter["id"], "I_NEG", load["id"], "1"),
             wire("return", load["id"], "2", supply["id"], "NEG"),
             wire("sense-low", load["id"], "2", wattmeter["id"], polarity[1])]
    if sense_polarity is not None:
        links.append(wire("sense-high", load["id"], "1", wattmeter["id"], polarity[0]))
    project = circuit(extras=[supply, wattmeter, load], wires=links)
    project["components"] = project["components"][1:]
    projected = registry.engine_project(project)
    engine = Bridge()
    try:
        reply = engine.command("solve-dc", project=projected)
        assert reply["type"] == "dc-snapshot", reply
        devices = reply["projection"]["components"]
        values = devices[wattmeter["id"]]["values"]
        current = 12 / 120.1
        assert values["currentA"] == pytest.approx(current)
        if sense_polarity is None:
            assert values["voltageV"] is None and values["powerW"] is None
            assert values["status"] == "floating-or-conflicting"
        else:
            assert values["voltageV"] == pytest.approx(sense_polarity * 120 * current)
            assert values["powerW"] == pytest.approx(sense_polarity * 120 * current ** 2)
            assert values["status"] == "ok"
        assert not any(identity.startswith("desktop-part-") for identity in devices)
        bench = engine.command("load-bench", session=1, project=projected)
        assert bench["type"] == "snapshot", bench
        assert bench["projection"]["components"][wattmeter["id"]]["values"] == values
    finally:
        engine.close()
