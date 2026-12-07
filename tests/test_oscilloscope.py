"""Verify simulator time, unknown intervals and the native scope workflow."""

from copy import deepcopy
from statistics import median

from PySide6.QtCore import Qt

from simulab_desktop.core.oscilloscope import Probe, ScopeCapture, available_probes
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path

from test_runtime import Bridge, circuit, component, wire


def test_wired_bench_solves_a_1khz_resistor_divider():
    registry = create_registry()
    source = registry.create("signal-generator")
    scope = registry.create("oscilloscope")
    first, second = (registry.create("resistor") for _ in range(2))
    project = circuit(extras=[source, scope, first, second], wires=[
        wire("a", source["id"], "OUT", first["id"], "1"),
        wire("b", first["id"], "2", second["id"], "1"),
        wire("c", second["id"], "2", source["id"], "GND"),
        wire("d", source["id"], "OUT", scope["id"], "CH1"),
        wire("e", second["id"], "1", scope["id"], "CH2"),
    ])
    project["components"] = project["components"][1:]
    projected = registry.engine_project(project)
    scope_row = next(row for row in projected["desktopDevices"] if row["id"] == scope["id"])
    engine = Bridge()
    try:
        loaded = engine.command("load-bench", session=1, project=projected)
        assert loaded["type"] == "snapshot"
        configured = engine.command("scope-probes", session=1, revision=1, probes=[
            {"mode": "terminal", "componentId": identity, "pinId": "J"}
            for identity in scope_row["channels"]])
        assert configured["type"] == "snapshot"
        result = engine.command("run", session=1, cycles=192)
        samples = result["oscilloscope"]["samples"]
        assert len(samples) >= 4
        assert {(row[1], row[2]) for row in samples} == {(0, 0), (5, 2.5)}
        rising = [when for when, high, _ in samples if high == 5]
        assert abs(rising[-1] - rising[-2] - 1000) < 1
    finally:
        engine.close()


def test_pattern_generator_drives_independent_bit_nets():
    registry = create_registry()
    source = registry.create("pattern-generator")
    source["properties"]["pattern"] = "00 01 80 81"
    scope = registry.create("oscilloscope")
    project = circuit(extras=[source, scope], wires=[
        wire("a", source["id"], "D0", scope["id"], "CH1"),
        wire("b", source["id"], "D7", scope["id"], "CH2"),
    ])
    project["components"] = project["components"][1:]
    projected = registry.engine_project(project)
    channels = next(row["channels"] for row in projected["desktopDevices"] if row["id"] == scope["id"])
    engine = Bridge()
    try:
        assert engine.command("load-bench", session=1, project=projected)["type"] == "snapshot"
        configured = engine.command("scope-probes", session=1, revision=1, probes=[
            {"mode": "terminal", "componentId": identity, "pinId": "J"} for identity in channels])
        result = engine.command("run", session=1, cycles=256)
        samples = configured["oscilloscope"]["samples"] + result["oscilloscope"]["samples"]
        assert [(time, first, second) for time, first, second in samples
                if time % 1000 == 0] == [(0, 0, 0), (1000, 5, 0), (2000, 0, 5), (3000, 5, 5), (4000, 0, 0)]
    finally:
        engine.close()


def test_s3_wired_scope_observes_fast_generator_with_rate_aware_slices():
    registry = create_registry()
    source = registry.create("signal-generator")
    source["properties"]["frequencyHz"] = 10000
    scope = registry.create("oscilloscope")
    project = circuit("yd-esp32-s3", extras=[source, scope],
                      wires=[wire("signal", source["id"], "OUT", scope["id"], "CH1")])
    engine = Bridge()
    try:
        assert engine.load("esp32s3", "esp32s3-reference.bin",
                           project=registry.engine_project(project))["type"] == "snapshot"
        engine.command("scope-probes", revision=2,
                       probes=[{"mode": "terminal", "componentId": scope["id"], "pinId": "J"}, None])
        result = engine.command("run", instructions=3_000_000)
        assert result["type"] == "snapshot"
        rises = [time for time, volts, _ in result["oscilloscope"]["samples"] if volts == 5]
        periods = [second - first for first, second in zip(rises, rises[1:])]
        assert len(periods) >= 100
        assert abs(median(periods) - 100) < 1
    finally:
        engine.close()


def frame(time_us, *, revision=1, target="uno", gpio=None, edges=(), samples=(), dropped=0, session=1):
    return {
        "session": session,
        "target": target,
        "snapshot": {
            "cycles": time_us * (240 if target == "esp32s3" else 16),
            "timeMicros": time_us,
            "gpio": gpio or {},
            "transitions": [dict(pin=pin, cycle=cycle, level=level) for pin, cycle, level in edges],
        },
        "oscilloscope": {"revision": revision, "samples": samples, "dropped": dropped},
    }


def test_gpio_edges_use_cpu_time_and_floating_intervals_are_gaps():
    capture = ScopeCapture()
    capture.configure(1, (Probe("gpio", "D13"), None))
    capture.ingest(frame(0, gpio={"D13": 0}))
    capture.ingest(frame(30, gpio={"D13": 1}, edges=[("D13", 64, 1), ("D13", 112, None), ("D13", 320, 1)]))
    assert capture.view(100).channels[0] == ((0, 0), (4, 5), (7, None), (20, 5))


def test_scope_breaks_lost_samples_and_ignores_old_probe_revisions():
    capture = ScopeCapture()
    capture.configure(2, (None, Probe("terminal", "A", "led")))
    assert not capture.ingest(frame(0, revision=1))
    capture.ingest(frame(100, revision=2, samples=[[100, None, 3.3]]))
    capture.ingest(frame(300, revision=2, samples=[[250, None, 2], [300, None, None]], dropped=3))
    view = capture.view(300)
    assert view.channels[1] == ((100, 3.3), (100, None), (250, 2), (300, None))
    assert view.dropped == 3
    capture.ingest(frame(0, revision=2, samples=[[0, None, 0]]))
    assert capture.view(300).channels[1] == ((0, 0),)


def test_scope_resolves_live_terminal_voltages_without_virtual_ports():
    engine = Bridge()
    try:
        project = circuit(extras=[component("led", "lamp")], wires=[wire("w", "mcu", "D13", "lamp", "A")])
        assert engine.load(project=project)["type"] == "snapshot"
        configured = engine.command("scope-probes", revision=7, probes=[
            {"mode": "terminal", "componentId": "lamp", "pinId": "A"},
            {"mode": "terminal", "componentId": "mcu", "pinId": "5V"},
        ])
        assert configured["oscilloscope"]["revision"] == 7
        assert configured["oscilloscope"]["samples"][-1] == [0, None, 5]
        run = engine.command("run", cycles=8_500_000)
        assert {sample[1] for sample in run["oscilloscope"]["samples"]} >= {0, 5}
        invalid = engine.command("scope-probes", revision=8, probes=[
            {"mode": "terminal", "componentId": "mcu", "pinId": "DEBUG"}, None,
        ])
        assert invalid["type"] == "scope-error"
        assert invalid["code"] == "INVALID_SCOPE_PROBE"
        assert engine.command("snapshot")["oscilloscope"]["revision"] == 7
    finally:
        engine.close()


def test_scope_accepts_esp32_batch_samples_from_real_micropython():
    engine = Bridge()
    try:
        assert engine.load("esp32s3", "esp32s3-reference.bin")["type"] == "snapshot"
        probes = (Probe("gpio", "GPIO4"), Probe("terminal", "P1.4", "mcu"))
        capture = ScopeCapture()
        capture.configure(1, probes)
        capture.ingest(engine.command("scope-probes", revision=1, probes=[probe.command() for probe in probes]))
        boot = engine.command("run", instructions=23_000_000)
        assert "MicroPython v1.29.0" in boot["snapshot"]["serial"]
        capture.ingest(boot)
        engine.command("uart", text="from machine import Pin; p=Pin(4,Pin.OUT); p.value(1)\r")
        capture.ingest(engine.command("run", instructions=5_000_000))
        engine.command("uart", text="p.value(0)\r")
        capture.ingest(engine.command("run", instructions=5_000_000))
        for channel in capture.view(1_000_000).channels:
            assert 3.3 in [value for _, value in channel[:-1]]
            assert channel[-1][1] == 0
    finally:
        engine.close()


def test_probe_choices_resolve_native_supply_and_named_port_aliases():
    registry = create_registry()
    supply = registry.create("dc-supply")
    supply["label"] = "Supply"
    ports = [registry.create("power-ground"), registry.create("power-ground")]
    project = circuit(extras=[supply, *ports])
    expanded = registry.engine_project(project)
    sources = available_probes(project, expanded, registry.pins)
    available = {label: probe for label, probe in sources}
    assert not any("DEBUG" in label for label in available)
    assert any(probe == Probe("terminal", "J", supply["id"]) for probe in available.values())
    assert sum(probe == Probe("terminal", "J", ports[0]["id"]) for _, probe in sources) == 2


def test_tools_menu_oscilloscope_displays_genuine_avr_waveform(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.open_path(resource_path("examples", "uno-blink.json"), example=True, confirm=False)
    tools = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Tools")
    next(action for action in tools.actions() if action.text() == "Oscilloscope").trigger()
    assert window._oscilloscope is None
    qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=window.view.viewport().rect().center())
    project = deepcopy(window.project)
    uno = next(part for part in project["components"] if part["kind"] == "uno")
    probe = next(part for part in project["components"] if part["kind"] == "oscilloscope")
    project["wires"].append(wire("scope-wire", uno["id"], "D13", probe["id"], "CH1"))
    window.commit_project(project)
    window.dirty = False
    window.load_reference()
    qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=10000)
    window.start_loaded()
    qtbot.waitUntil(lambda: window._oscilloscope is not None and window._oscilloscope.isVisible())
    scope = window._oscilloscope
    qtbot.waitUntil(lambda: {value for _, value in scope.plot.trace.channels[0]} >= {0, 5}, timeout=10000)
    scope.hold.click()
    held = scope.plot.trace
    qtbot.wait(100)
    assert scope.plot.trace is held
    scope.close()
    window._open_oscilloscope()
    assert [label.text() for label in scope.wiring] == ["Wired", "Unwired"]
    scope.close()
    window.dirty = False
    window.close()


def test_run_opens_the_wired_1khz_lab_without_firmware(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    tools = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Tools")
    next(action for action in tools.actions() if action.text() == "1 kHz Oscilloscope Lab").trigger()
    window.dirty = False
    assert window._oscilloscope is None
    window.run_action.trigger()
    qtbot.waitUntil(lambda: window._oscilloscope is not None and
                    "1000 Hz" in window._oscilloscope.status.text(), timeout=10000)
    scope = window._oscilloscope
    assert [label.text() for label in scope.wiring] == ["Wired", "Wired"]
    assert {value for _, value in scope.plot.trace.channels[0]} == {0, 5}
    assert {value for _, value in scope.plot.trace.channels[1]} == {0, 2.5}
    scope.display_mode.setCurrentIndex(1)
    assert scope.plot.logic
    window.stop_simulation()
    qtbot.waitUntil(lambda: window.runtime_state == "stopped")
    window.dirty = False
    window.close()


def test_signal_generator_tool_places_a_configurable_source(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    tools = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Tools")
    next(action for action in tools.actions() if action.text() == "Signal Generator").trigger()
    qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=window.view.viewport().rect().center())
    window.dirty = False
    source, = window.project["components"]
    assert source["kind"] == "signal-generator"
    pins = window.scene.parts[source["id"]].pins
    assert set(pins) == {"OUT", "GND"}
    assert pins["GND"].pos().y() - pins["OUT"].pos().y() >= 30
    window.inspector.set_component(source)
    shape = window.inspector.fields["waveform"]
    assert [shape.itemText(row) for row in range(shape.count())] == ["square", "sine", "triangle", "sawtooth"]
    shape.setCurrentText("triangle")
    window.inspector.apply()
    window.dirty = False
    assert window.project["components"][0]["properties"]["waveform"] == "triangle"
    window.close()
