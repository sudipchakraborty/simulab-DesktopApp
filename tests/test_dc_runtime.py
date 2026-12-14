"""Exercise boardless circuits through the existing Node engine transport."""

from copy import deepcopy

import pytest

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.editing import add_component, connect
from simulab_desktop.core.registry import create_registry
from test_runtime import Bridge, circuit, component, wire


def _circuit(kinds, wires, properties=None, second_sheet=()):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    if second_sheet:
        project["sheets"] = [
            {"id": "power", "name": "Power", "width": 1200, "height": 800},
            {"id": "lamp", "name": "Lamp", "width": 1200, "height": 800},
        ]
    for identity, kind in kinds.items():
        part = registry.create(kind)
        part["id"] = identity
        if identity in second_sheet:
            part["sheetId"] = "lamp"
        part["properties"].update((properties or {}).get(identity, {}))
        project = add_component(project, part, registry)
    for source, source_pin, target, target_pin in wires:
        project = connect(project, {"componentId": source, "pinId": source_pin},
                          {"componentId": target, "pinId": target_pin}, registry)
    return registry.engine_project(project)


def _led_branch(reversed_polarity=False):
    pos, neg = ("K", "A") if reversed_polarity else ("A", "K")
    return _circuit(
        {"source": "dc-supply", "resistor": "resistor-zigzag", "led": "led-green", "button": "switch-push-to-on"},
        [
            ("source", "POS", "resistor", "1"), ("resistor", "2", "led", pos),
            ("led", neg, "button", "2"), ("button", "1", "source", "NEG"),
        ],
        {"source": {"voltage": 5.0}},
    )


@pytest.fixture
def bridge():
    process = Bridge()
    try:
        yield process
    finally:
        process.close()


def test_boardless_led_tracks_press_release_and_polarity(bridge):
    project = _led_branch()
    for pressed, lit in ((False, False), (True, True), (False, False)):
        result = deepcopy(project)
        button = next(part for part in result["components"] if part["id"] == "button")
        button["properties"]["pressed"] = pressed
        reply = bridge.command("solve-dc", project=result)
        assert reply["type"] == "dc-snapshot", reply
        assert reply["projection"]["components"]["button"]["values"]["pressed"] is pressed
        assert (reply["projection"]["ledStates"]["led"] is True) is lit
        assert not reply["projection"]["issues"]

    reverse = _led_branch(reversed_polarity=True)
    next(part for part in reverse["components"] if part["id"] == "button")["properties"]["pressed"] = True
    reply = bridge.command("solve-dc", project=reverse)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["ledStates"]["led"] is False


def test_power_switch_flyback_carries_stored_winding_current_after_turn_off(bridge):
    project = _circuit(
        {"battery": "dc-supply", "gate-supply": "dc-supply", "button": "switch-push-to-on",
         "bias": "resistor", "driver": "irf520", "motor": "dc-motor", "flyback": "diode-1n4007"},
        [
            ("battery", "NEG", "gate-supply", "NEG"), ("battery", "NEG", "driver", "S"),
            ("battery", "NEG", "bias", "2"), ("gate-supply", "POS", "button", "1"),
            ("button", "2", "driver", "G"), ("driver", "G", "bias", "1"),
            ("battery", "POS", "motor", "POS"), ("motor", "POS", "flyback", "K"),
            ("motor", "NEG", "driver", "D"), ("driver", "D", "flyback", "A"),
        ],
        {"battery": {"voltage": 9}, "gate-supply": {"voltage": 5}, "bias": {"resistanceOhms": 10000},
         "motor": {"ratedVoltage": 9, "ratedRpm": 9000, "resistance": 18, "windingInductanceH": .002}},
    )
    bridge.session = 1
    opened = bridge.command("load-bench", project=project)
    assert opened["type"] == "snapshot", opened
    assert opened["projection"]["components"]["motor"]["values"]["currentA"] == 0
    bridge.command("device", componentId="button", properties={"pressed": True})
    energized = bridge.command("run", cycles=48)["projection"]["components"]
    current = energized["motor"]["values"]["currentA"]
    assert .4 < current < .5
    assert energized["driver"]["values"]["channelCurrentA"] == pytest.approx(current)
    assert energized["flyback"]["values"]["forwardCurrentA"] == 0

    edge = bridge.command("device", componentId="button", properties={"pressed": False})["projection"]
    assert not edge["issues"]
    released = edge["components"]
    assert released["driver"]["values"]["conducting"] is False
    assert released["flyback"]["values"]["forwardCurrentA"] == pytest.approx(current, rel=.001)
    assert released["driver"]["values"]["drainSourceV"] == pytest.approx(9.65 + .45 * current, rel=.001)
    decayed = bridge.command("run", cycles=12)["projection"]["components"]
    assert decayed["motor"]["values"]["currentA"] == pytest.approx(0, abs=.001)
    assert decayed["flyback"]["values"]["forwardCurrentA"] == 0


def test_led_defaults_control_real_current_and_visible_threshold(bridge):
    project = _led_branch()
    next(part for part in project["components"] if part["id"] == "button")["properties"]["pressed"] = True
    led = next(part for part in project["components"] if part["id"] == "led")
    led["properties"].update(forwardVoltageV=2, forwardResistanceOhms=30, minimumVisibleCurrentMa=10)
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    projection = reply["projection"]
    assert projection["ledStates"]["led"] is True
    values = projection["components"]["led"]["values"]
    assert values["forwardCurrentMa"] == pytest.approx(12)
    assert values["anodeToCathodeV"] == pytest.approx(2.36)
    led["properties"]["minimumVisibleCurrentMa"] = 15
    projection = bridge.command("solve-dc", project=project)["projection"]
    assert projection["ledStates"]["led"] is False
    assert projection["components"]["led"]["values"]["forwardCurrentMa"] == pytest.approx(12)
    led["properties"]["forwardVoltageV"] = 5.5
    projection = bridge.command("solve-dc", project=project)["projection"]
    assert projection["ledStates"]["led"] is False
    assert projection["components"]["led"]["values"]["forwardCurrentMa"] == 0


def test_rgb_led_channels_share_the_wired_cathode_voltage(bridge):
    project = _circuit(
        {"supply": "dc-supply", "bias": "dc-supply", "lamp": "rgb-led-common-cathode",
         "red": "resistor", "blue": "resistor"},
        [
            ("supply", "POS", "red", "1"), ("red", "2", "lamp", "R"),
            ("supply", "POS", "blue", "1"), ("blue", "2", "lamp", "B"),
            ("supply", "NEG", "lamp", "G"), ("bias", "POS", "lamp", "K"),
        ],
        {"supply": {"voltage": 5}, "bias": {"voltage": 1},
         "lamp": {"redForwardVoltageV": 2, "blueForwardVoltageV": 3, "forwardResistanceOhms": 30}},
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    projection = reply["projection"]
    assert projection["ledStates"]["lamp"] is True
    channels = projection["components"]["lamp"]["values"]["channels"]
    assert {pin: channel["lit"] for pin, channel in channels.items()} == {"R": True, "G": False, "B": True}
    assert channels["R"]["forwardCurrentMa"] == pytest.approx(8)
    assert channels["B"]["forwardCurrentMa"] == pytest.approx(4)
    assert channels["G"]["forwardCurrentMa"] == 0
    assert channels["G"]["anodeToCathodeV"] == pytest.approx(-1)

    project["wires"] = [link for link in project["wires"] if link["to"] != {"componentId": "lamp", "pinId": "K"}]
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    projection = reply["projection"]
    assert projection["ledStates"]["lamp"] is None
    channels = projection["components"]["lamp"]["values"]["channels"]
    assert all(channel["forwardCurrentMa"] is None for channel in channels.values())


@pytest.mark.parametrize(("voltage", "positive", "lit"), [(5, "1", "G"), (5, "2", "R"), (.5, "1", None)])
def test_two_terminal_bicolor_led_selects_die_by_supply_polarity(bridge, voltage, positive, lit):
    negative = "2" if positive == "1" else "1"
    project = _circuit(
        {"source": "dc-supply", "load": "resistor", "lamp": "led-bicolor-antiparallel"},
        [("source", "POS", "load", "1"), ("load", "2", "lamp", positive), ("lamp", negative, "source", "NEG")],
        {"source": {"voltage": voltage}, "lamp": {"redForwardVoltageV": 1.8, "greenForwardVoltageV": 2.2,
                                                 "forwardResistanceOhms": 30}},
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    channels = reply["projection"]["components"]["lamp"]["values"]["channels"]
    assert set(channels) == {"R", "G"}
    for channel, forward_voltage in (("R", 1.8), ("G", 2.2)):
        assert channels[channel]["lit"] is (channel == lit)
        expected = (voltage - forward_voltage) * 1000 / 250 if channel == lit else 0
        assert channels[channel]["forwardCurrentMa"] == pytest.approx(expected)
    assert channels["G"]["anodeToCathodeV"] == pytest.approx(-channels["R"]["anodeToCathodeV"])
    assert reply["projection"]["ledStates"]["lamp"] is (lit is not None)
    assert not reply["projection"]["issues"]


def test_series_antiparallel_leds_conduct_through_an_initially_floating_midpoint(bridge):
    values = {"redForwardVoltageV": 1.8, "greenForwardVoltageV": 2.2, "forwardResistanceOhms": 30}
    project = _circuit(
        {"source": "dc-supply", "load": "resistor", "first": "led-bicolor-antiparallel",
         "second": "led-bicolor-antiparallel"},
        [("source", "POS", "load", "1"), ("load", "2", "first", "1"), ("first", "2", "second", "2"),
         ("second", "1", "source", "NEG")],
        {"source": {"voltage": 5}, "first": values, "second": values},
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    for identity, active, inactive in (("first", "G", "R"), ("second", "R", "G")):
        channels = reply["projection"]["components"][identity]["values"]["channels"]
        assert channels[active]["lit"] is True and channels[inactive]["lit"] is False
        assert channels[active]["forwardCurrentMa"] == pytest.approx((5 - 2.2 - 1.8) * 1000 / 280)
        assert channels[inactive]["forwardCurrentMa"] == 0
    assert not reply["projection"]["issues"]


@pytest.mark.parametrize(("kind", "common", "common_rail", "branch_rail"), [
    ("led-bicolor-common-cathode", "K", "NEG", "POS"),
    ("led-bicolor-common-anode", "A", "POS", "NEG"),
])
@pytest.mark.parametrize("red_enabled", [True, False])
def test_three_terminal_bicolor_led_measures_both_branches_independently(
    bridge, kind, common, common_rail, branch_rail, red_enabled,
):
    links = [("source", common_rail, "lamp", common), ("source", branch_rail, "green", "1"),
             ("green", "2", "lamp", "G"), ("red", "2", "lamp", "R"),
             ("source", branch_rail if red_enabled else common_rail, "red", "1")]
    project = _circuit(
        {"source": "dc-supply", "red": "resistor", "green": "resistor", "lamp": kind}, links,
        {"source": {"voltage": 5}, "green": {"resistanceOhms": 330},
         "lamp": {"redForwardVoltageV": 1.8, "greenForwardVoltageV": 2.2, "forwardResistanceOhms": 30}},
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    channels = reply["projection"]["components"]["lamp"]["values"]["channels"]
    assert set(channels) == {"R", "G"}
    assert channels["G"]["lit"] is True and channels["R"]["lit"] is red_enabled
    assert channels["G"]["forwardCurrentMa"] == pytest.approx((5 - 2.2) * 1000 / 360)
    assert channels["R"]["forwardCurrentMa"] == pytest.approx((5 - 1.8) * 1000 / 250 if red_enabled else 0)
    assert reply["projection"]["ledStates"]["lamp"] is True
    assert not reply["projection"]["issues"]


def test_named_5v_and_ground_feed_the_shared_resistor_common_anode_circuit(bridge):
    project = _circuit(
        {"positive": "power-5v", "load": "resistor-zigzag", "lamp": "led-bicolor-common-anode",
         "negative": "power-ground", "unused": "led"},
        [("positive", "P", "load", "1"), ("load", "2", "lamp", "A"),
         ("lamp", "R", "negative", "P"), ("lamp", "G", "lamp", "R")],
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    projection = reply["projection"]
    assert projection["ledStates"] == {"lamp": True, "unused": None}
    channels = projection["components"]["lamp"]["values"]["channels"]
    assert channels["R"]["forwardCurrentMa"] == pytest.approx((5 - 1.8) * 1000 / 230)
    assert channels["R"]["lit"] is True and channels["G"]["lit"] is False
    assert channels["G"]["forwardCurrentMa"] == 0
    assert channels["G"]["anodeToCathodeV"] == pytest.approx(channels["R"]["anodeToCathodeV"])
    bench = bridge.command("load-bench", session=1, project=project)
    assert bench["type"] == "snapshot", bench
    assert bench["projection"]["components"]["lamp"]["values"]["channels"] == channels


@pytest.mark.parametrize(("kind", "name", "expect"), [
    ("power-3v3", "3.3V", 3.3), ("power-3v3", "External 3.3V", None),
    ("power-12v", "12V", 12), ("power-5v", "USB", None), ("power-vcc", "VCC", None),
    ("power-earth", "PE", None), ("power-analog-ground", "AGND", None),
    ("input-port", "5V", None),
])
def test_only_canonical_voltage_symbols_supply_nominal_voltage(bridge, kind, name, expect):
    project = _circuit({"positive": kind, "negative": "power-ground", "meter": "voltmeter"},
                       [("positive", "P", "meter", "POS"), ("negative", "P", "meter", "NEG")],
                       {"positive": {"netName": name}})
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["components"]["meter"]["values"]["voltageV"] == expect


@pytest.mark.parametrize(("pin", "expect"), [("POS", 3.3), ("NEG", 0)])
def test_explicit_direct_voltage_overrides_nominal_power_rail_even_when_zero(bridge, pin, expect):
    project = _circuit({"power": "power-5v", "ground": "power-ground", "source": "dc-supply", "meter": "voltmeter"},
                       [("source", pin, "power", "P"), ("power", "P", "meter", "POS"),
                        ("ground", "P", "meter", "NEG")], {"source": {"voltage": 3.3}})
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["components"]["meter"]["values"]["voltageV"] == expect


def test_nominal_rail_is_not_overridden_by_a_resistor_to_another_voltage(bridge):
    project = _circuit(
        {"power": "power-5v", "ground": "power-ground", "source": "dc-supply", "pull": "resistor", "meter": "voltmeter"},
        [("source", "NEG", "pull", "1"), ("pull", "2", "power", "P"), ("power", "P", "meter", "POS"),
         ("ground", "P", "meter", "NEG")],
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["components"]["meter"]["values"]["voltageV"] == 5


def test_short_between_nominal_power_and_ground_reports_a_conflict(bridge):
    project = _circuit(
        {"power": "power-5v", "ground": "power-ground", "meter": "voltmeter"},
        [("power", "P", "ground", "P"), ("power", "P", "meter", "POS"), ("ground", "P", "meter", "NEG")],
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["components"]["meter"]["values"]["voltageV"] is None
    assert "Conflicting ideal voltage sources in resistive island" in reply["projection"]["issues"]


def test_real_uno_firmware_drives_one_rgb_channel_independently(bridge):
    anodes = [("R", "5V"), ("G", "D13"), ("B", "GND")]
    project = circuit(extras=[
        component("rgb-led-common-cathode", "lamp"),
        *(component("resistor", f"limiter-{pin}") for pin, _ in anodes),
    ], wires=[
        *(wire(f"drive-{pin}", "mcu", output, f"limiter-{pin}", "1") for pin, output in anodes),
        *(wire(f"input-{pin}", f"limiter-{pin}", "2", "lamp", pin) for pin, _ in anodes),
        wire("return", "lamp", "K", "mcu", "GND"),
    ])
    loaded = bridge.load(project=create_registry().engine_project(project))
    assert loaded["type"] == "snapshot", loaded

    high = bridge.command("run", cycles=5_000_000)
    assert high["type"] == "snapshot", high
    assert high["snapshot"]["gpio"]["D13"] == 1
    channels = high["projection"]["components"]["lamp"]["values"]["channels"]
    assert {pin: channel["lit"] for pin, channel in channels.items()} == {"R": True, "G": True, "B": False}
    assert channels["G"]["forwardCurrentMa"] == pytest.approx((5 - 2.2) * 1000 / 230)

    updated = bridge.command("device", componentId="lamp", properties={"greenForwardVoltageV": 3})
    assert updated["type"] == "snapshot", updated
    assert updated["snapshot"]["cycles"] == high["snapshot"]["cycles"]
    adjusted_channels = updated["projection"]["components"]["lamp"]["values"]["channels"]
    assert adjusted_channels["G"]["forwardCurrentMa"] == pytest.approx((5 - 3) * 1000 / 230)
    assert adjusted_channels["R"] == channels["R"]

    rejected = bridge.command("device", componentId="lamp", properties={"greenForwardVoltageV": -1})
    assert rejected["code"] == "INVALID_DEVICE", rejected
    low = bridge.command("run", cycles=4_000_000)
    assert low["type"] == "snapshot", low
    assert low["snapshot"]["gpio"]["D13"] == 0
    channels = low["projection"]["components"]["lamp"]["values"]["channels"]
    assert {pin: channel["lit"] for pin, channel in channels.items()} == {"R": True, "G": False, "B": False}
    assert channels["G"]["forwardCurrentMa"] == 0


def test_circuit_validation_rejects_out_of_range_rgb_die_voltage():
    project = circuit(extras=[component("rgb-led-common-cathode", "lamp", {"blueForwardVoltageV": -1})])
    with pytest.raises(ValueError, match="blueForwardVoltageV"):
        create_registry().engine_project(project)


def test_boardless_relay_and_meter_resolve_after_contacts_settle(bridge):
    project = _circuit(
        {"source": "dc-supply", "relay": "relay-spdt", "meter": "voltmeter"}, [
            ("source", "POS", "relay", "COIL_POS"), ("source", "NEG", "relay", "COIL_NEG"),
            ("source", "POS", "relay", "COM"), ("relay", "NO", "meter", "POS"),
            ("source", "NEG", "meter", "NEG"),
        ],
        {"source": {"voltage": 5.0}},
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    components = reply["projection"]["components"]
    assert components["relay"]["values"]["energized"] is True
    assert components["meter"]["values"]["voltageV"] == pytest.approx(5)


def test_boardless_named_ports_carry_power_between_sheets(bridge):
    project = _circuit(
        {"source": "dc-supply", "led": "led-green", "resistor": "resistor-rectangle",
         "send": "output-port", "receive": "input-port",
         "return": "bidirectional-port", "ground": "bidirectional-port"},
        [
            ("source", "POS", "send", "P"), ("source", "NEG", "ground", "P"),
            ("receive", "P", "resistor", "1"), ("resistor", "2", "led", "A"),
            ("led", "K", "return", "P"),
        ],
        {"source": {"voltage": 5.0}, "send": {"netName": "Power"},
         "receive": {"netName": "Power"}, "return": {"netName": "Ground"},
         "ground": {"netName": "Ground"}},
        second_sheet=("led", "resistor", "receive", "return"),
    )
    reply = bridge.command("solve-dc", project=project)
    assert reply["type"] == "dc-snapshot", reply
    assert reply["projection"]["ledStates"]["led"] is True


def test_dc_preview_rejects_unsupported_components_without_firmware_side_effects(bridge):
    assert bridge.load()["type"] == "snapshot"
    project = _circuit({"source": "dc-supply", "rtc": "ds3231"}, [])
    reply = bridge.command("solve-dc", session=0, project=project)
    assert reply["type"] == "error"
    assert reply["code"] == "DC_UNSUPPORTED_COMPONENT"
    assert "ds3231" in reply["message"]
    supported = bridge.command("solve-dc", session=0, project=_led_branch())
    assert supported["type"] == "dc-snapshot", supported
    assert bridge.command("run", cycles=2_000)["snapshot"]["cycles"] > 0
