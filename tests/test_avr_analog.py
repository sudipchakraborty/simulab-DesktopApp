"""Exercise the official AVR8js peripheral through compiled Arduino analogRead code."""

import pytest

from test_dc_runtime import _circuit, bridge
from test_runtime import ROOT


@pytest.mark.parametrize(("board", "signal"), [("uno", "A0"), ("nano", "A7"), ("mega2560", "A15")])
def test_reads_resolved_voltage_and_reference_after_reset(bridge, board, signal):
    project = _circuit({"mcu": board, "input": "lm35", "reference": "dc-supply"}, [
        ("input", "VCC", "mcu", "5V"), ("input", "OUT", "mcu", signal), ("input", "GND", "mcu", "GND"),
        ("reference", "POS", "mcu", "AREF"), ("reference", "NEG", "mcu", "GND"),
        ("mcu", "A1", "mcu", "GND"),
    ], {"input": {"temperatureC": 25}, "reference": {"voltage": 2.0}})
    firmware = (ROOT / "tests" / "fixtures" / "avr_adc" / f"{board}.hex").read_text("ascii")
    loaded = bridge.command("load", target=board, project=project, hex=firmware)
    assert loaded["type"] == "snapshot", loaded
    for operation in (None, "reset", "stop"):
        if operation:
            assert bridge.command(operation)["type"] == "snapshot"
        run = bridge.command("run", cycles=700_000)
        assert run["type"] == "snapshot", run
        assert run["snapshot"]["serial"].splitlines() == ["AVCC=51", "AREF=128", "ground=0"]
    assert loaded["capabilities"]["adc"] is True
