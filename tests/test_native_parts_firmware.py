"""Exercise native display and I2C parts from compiled ATmega328P firmware."""

import hashlib
import json
import subprocess

import pytest

from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path

from test_runtime import Bridge, circuit, component, wire


def connected_project(parts, connections):
    registry = create_registry()
    wires = [wire(f"w{index}", "mcu", mcu_pin, identity, part_pin)
             for index, (mcu_pin, identity, part_pin) in enumerate(connections)]
    return registry.engine_project(circuit(extras=parts, wires=wires))


def test_avr_fixture_provenance():
    metadata = json.loads(resource_path("firmware", "native-parts-metadata.json").read_text("utf-8"))
    for name, digest in metadata["sha256"].items():
        assert hashlib.sha256(resource_path("firmware", name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(("kind", "rows"), [("lcd1602", 2), ("lcd1604", 4)])
def test_avr_hd44780_initialization_text_and_ddram_readback(kind, rows):
    project = connected_project([component(kind, "lcd")], [
        ("5V", "lcd", "VDD"), ("GND", "lcd", "VSS"), ("D8", "lcd", "RS"),
        ("D9", "lcd", "E"), ("D10", "lcd", "RW"),
        *((f"D{index}", "lcd", f"D{index}") for index in range(4, 8)),
    ])
    engine = Bridge()
    try:
        loaded = engine.load(project=project, fixture="native-lcd.hex")
        assert loaded["type"] == "snapshot", loaded
        result = engine.command("run", cycles=1_150_000)
        assert result["type"] == "snapshot", result
        values = result["projection"]["components"]["lcd"]["values"]
        assert values["powered"] and values["displayOn"]
        assert [values[f"row{row}"].rstrip() for row in range(1, rows + 1)] == [
            "AVR LCD", "ROW TWO", "ROW THREE", "ROW FOUR",
        ][:rows]
        assert result["snapshot"]["gpio"]["D13"] == 1, "Firmware did not read back the first DDRAM byte"
    finally:
        engine.close()


def test_avr_twi_ds1307_clock_ram_and_pcf8574t_address_and_port():
    project = connected_project([
        component("ds1307", "rtc", {"epoch": "2026-01-01T00:00:00Z"}),
        component("pcf8574t", "pcf"),
    ], [
        *((pin, identity, target) for identity in ("rtc", "pcf") for pin, target in (
            ("5V", "VCC"), ("GND", "GND"), ("A4", "SDA"), ("A5", "SCL"),
        )),
        ("GND", "rtc", "VBAT"), ("5V", "pcf", "A0"), ("GND", "pcf", "A1"),
        ("5V", "pcf", "A2"), ("D2", "pcf", "P0"),
    ])
    engine = Bridge()
    try:
        loaded = engine.load(project=project, fixture="native-i2c.hex")
        assert loaded["type"] == "snapshot", loaded
        result = engine.command("run", cycles=120_000)
        assert result["type"] == "snapshot", result
        projection = result["projection"]
        rtc = projection["components"]["rtc"]["values"]
        pcf = projection["components"]["pcf"]["values"]
        assert rtc["halted"] and rtc["dateTime"] == "2026-01-01T12:34:56.000Z"
        assert pcf["address"] == 0x25 and pcf["latch"] == pcf["port"] == 0xfd
        assert any(item["address"] == 0x24 and not item["ack"] for item in projection["i2c"])
        traffic = projection["busMonitor"]["i2c"]
        assert any(row["address"] == 0x24 and row["direction"] == "address" and not row["ack"] for row in traffic)
        assert any(row["address"] == 0x25 and row["direction"] == "write" and row["bytes"] == [0xfd] for row in traffic)
        assert any(row["address"] == 0x68 and row["direction"] == "read" and row["bytes"] == [0x34] for row in traffic)
        gpio = result["snapshot"]["gpio"]
        assert gpio["D7"] == 1, "Firmware RTC transaction assertions failed"
        assert gpio["D8"] == 1, "Firmware PCF8574T transaction assertions failed"
        assert gpio["D13"] == 1
    finally:
        engine.close()


@pytest.mark.parametrize("header_suffix", ["", "2"], ids=["main", "pass-through"])
def test_avr_twi_ds3231_module_uses_either_board_header(header_suffix):
    registry = create_registry()
    module = registry.create("ds3231-module")
    module["id"] = "rtc"
    connections = (("5V", "VCC"), ("GND", "GND"), ("A4", "SDA"), ("A5", "SCL"))
    links = [wire(model_pin, "mcu", board_pin, "rtc", model_pin + header_suffix)
             for board_pin, model_pin in connections]
    project = circuit(extras=[module], wires=links)

    rtc_nets = [{end["pinId"] for end in net["endpoints"] if end["componentId"] == "rtc"}
                for net in build_nets(project, registry)]
    for _, model_pin in connections:
        assert {model_pin, model_pin + "2"} in rtc_nets

    engine_project = registry.engine_project(project)
    assert {item["to"]["pinId"] for item in engine_project["wires"]} == {pin for _, pin in connections}
    other_header = "" if header_suffix else "2"
    duplicate_link = wire("shared-sda", "mcu", "A4", "rtc", "SDA" + other_header)
    redundant = {**project, "wires": [*links, duplicate_link]}
    assert registry.engine_project(redundant)["wires"] == engine_project["wires"]
    engine = Bridge()
    try:
        loaded = engine.load(project=engine_project, fixture="native-i2c.hex")
        assert loaded["type"] == "snapshot", loaded
        result = engine.command("run", cycles=120_000)
        assert result["type"] == "snapshot", result
        projection = result["projection"]
        rtc = projection["components"]["rtc"]
        assert not rtc["warnings"]
        # The fixture writes the calendar registers common to both RTC models.
        assert rtc["values"]["iso"].endswith("T12:34:56.000Z")
        assert any(item["address"] == 0x68 and item["direction"] == "read" and item["ack"]
                   for item in projection["busMonitor"]["i2c"])
    finally:
        engine.close()


def test_ds1307_sq_wave_is_high_impedance_without_either_supply():
    model = resource_path("../runtime", "part-i2c.mjs").resolve().as_uri()
    code = f"""
        import {{ Ds1307 }} from {json.dumps(model)};
        const rtc = new Ds1307('2026-01-01T00:00:00Z');
        const unpowered = rtc.update(0, {{ GND: 0 }});
        const backup = rtc.update(0, {{ GND: 0, VCC: 0, VBAT: 3 }});
        const primary = rtc.update(1_000_000, {{ GND: 0, VCC: 5, VBAT: 0 }});
        console.log(JSON.stringify([unpowered.outputs.SQW, backup.outputs.SQW, primary.outputs.SQW, rtc.address]));
    """
    result = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=10, check=True)
    assert json.loads(result.stdout) == [None, 0, 0, 0x68]
