"""Verify repeatable folder import, model matching and genuine KiCad footprint inspection."""

from dataclasses import replace
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QPushButton

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.components.kicad_folder import prepare_kicad_folder, publish_kicad_folder
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints.kicad_library import KiCadFootprintLibrary
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.kicad_model_binding import KiCadModelBindingDialog
from simulab_desktop.ui.main_window import MainWindow

from test_native_parts import _avr_tool
from test_runtime import Bridge, circuit, wire


def _write_symbols(root, symbol="MICROSD_CARD", labels=("CS", "SCK", "MOSI", "MISO", "VCC", "GND")):
    path = root / "Kicad-Library.kicad_sym"
    pins = "".join(f'(pin passive line (at -5.08 {index * 2.54} 0) (length 2.54) '
                   f'(name "{name}" (effects (font (size 1 1)))) (number "{index}" (effects (font (size 1 1)))))'
                   for index, name in enumerate(labels, 1))
    path.write_text(f'''(kicad_symbol_lib (version 20231120) (generator test)
        (symbol "{symbol}" (property "Reference" "J") (property "Value" "{symbol}")
            (symbol "{symbol}_1_1" {pins})))''', encoding="utf-8")
    return path


def _toolchain():
    try:
        return KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"KiCad toolchain is unavailable: {error}")


def _write_footprint(root):
    folder = root / "Kicad-Footprint.pretty"
    folder.mkdir()
    pads = "".join(f'(pad "{i}" smd rect (at {i * 2} 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))'
                   for i in range(1, 7))
    path = folder / "MICROSD CARD ADAPTER.kicad_mod"
    path.write_text(f'(footprint "MICROSD CARD ADAPTER" (version 20240108) (generator test) (layer "F.Cu") {pads})',
                    encoding="utf-8")
    return path


def test_folder_asset_import_is_repeatable_and_preserves_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    symbol, footprint = _write_symbols(source), _write_footprint(source)
    contents = symbol.read_bytes(), footprint.read_bytes()
    registry = create_registry()
    library = ComponentLibrary(tmp_path / "components", registry)
    footprints = KiCadFootprintLibrary(tmp_path / "footprints")
    inspect = _toolchain().inspect_footprints
    batch = prepare_kicad_folder(source, footprints, inspect, library.models)
    assert len(batch.designs) == batch.footprints == 1 and batch.issues == ()
    design, = batch.designs
    assert design.model == "microsd-module"
    assert design.kicad_footprint == "Kicad-Footprint:MICROSD CARD ADAPTER"
    assert publish_kicad_folder(batch, library) == ((design.kind,), 0, ())
    assert publish_kicad_folder(prepare_kicad_folder(source, footprints, inspect, library.models), library) == ((), 1, ())
    entry, = footprints.entries()
    assert entry.path.read_bytes() == contents[1] and (symbol.read_bytes(), footprint.read_bytes()) == contents
    reopened = ComponentLibrary(library.directory, create_registry())
    assert not reopened.load()
    assert reopened.designs[design.kind] == design


def test_folder_command_adds_an_imported_model_to_the_visible_component_library(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "sources"
    source.mkdir()
    _write_symbols(source)
    window = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_selected_component_kind", lambda: "voltmeter")
    window._open_component_workspace()
    workspace = window._component_workspace
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(source))
    workspace._import_folder_button.click()
    qtbot.waitUntil(lambda: workspace._folder_task is None, timeout=10000)
    kind, = window.component_library.designs
    assert kind in window.library.visible_kinds()
    assert workspace.component.entry.findData(kind) > 0
    workspace.hide()


def test_same_named_libraries_import_separately_and_reimport_preserves_edits(tmp_path):
    first, second = tmp_path / "vendor-a", tmp_path / "vendor-b"
    first.mkdir()
    second.mkdir()
    _write_symbols(first)
    other = _write_symbols(second)
    other.write_text(other.read_text(encoding="utf-8").replace("at -5.08", "at -7.62"), encoding="utf-8")
    library = ComponentLibrary(tmp_path / "parts", create_registry())
    footprints = KiCadFootprintLibrary(tmp_path / "packages")
    original = prepare_kicad_folder(first, footprints, None, library.models)
    different = prepare_kicad_folder(second, footprints, None, library.models)
    first_kinds, _, _ = publish_kicad_folder(original, library)
    second_kinds, _, issues = publish_kicad_folder(different, library)
    assert len(first_kinds) == len(second_kinds) == 1 and first_kinds != second_kinds and not issues
    first_design = library.designs[first_kinds[0]]
    library.save(replace(first_design, description="Local edits"))
    assert publish_kicad_folder(original, library) == ((), 1, ())
    assert library.designs[first_kinds[0]].description == "Local edits"


def test_assign_model_creates_an_independent_modeled_variant(qtbot, tmp_path):
    _write_symbols(tmp_path, "User LED", ("A", "K"))
    registry = create_registry()
    library = ComponentLibrary(tmp_path / "components", registry)
    batch = prepare_kicad_folder(tmp_path, KiCadFootprintLibrary(tmp_path / "packages"), None, library.models)
    (original,), _, issues = publish_kicad_folder(batch, library)
    assert not issues
    panel = ComponentEditorPanel(library, initial_kind=original)
    qtbot.addWidget(panel)

    def choose_model():
        dialog = panel.findChild(KiCadModelBindingDialog)
        dialog.selector.setCurrentIndex(dialog.selector.findData("led"))
        if dialog._use.isEnabled():
            dialog._use.click()
        else:
            dialog.reject()

    QTimer.singleShot(0, choose_model)
    panel.findChild(QPushButton, "assignKiCadSimulationModel").click()
    kind = panel.design().kind
    assert kind != original and panel.design().model == "led"
    assert panel._save()
    assert registry.get(original)["schematicOnly"]
    assert registry.get(kind)["engineKind"] == "led"


def test_firmware_uses_imported_microsd_variant_from_a_real_symbol(tmp_path):
    _write_symbols(tmp_path)
    registry = create_registry()
    library = ComponentLibrary(tmp_path / "components", registry)
    batch = prepare_kicad_folder(tmp_path, KiCadFootprintLibrary(tmp_path / "footprints"), None, library.models)
    kinds, _, issues = publish_kicad_folder(batch, library)
    assert not issues
    card = registry.create(kinds[0])
    card["id"] = "card"
    assert registry.get(kinds[0])["pins"][0]["padNumbers"] == ("1",)
    image, elf = tmp_path / "sd.hex", tmp_path / "sd.elf"
    subprocess.run([_avr_tool("avr-gcc"), "-mmcu=atmega328p", "-Os", str(Path(__file__).with_name("sd_spi_firmware.c")),
                    "-o", str(elf)], check=True, timeout=20)
    subprocess.run([_avr_tool("avr-objcopy"), "-O", "ihex", "-R", ".eeprom", str(elf), str(image)], check=True, timeout=20)
    wiring = [("5V", "VCC"), ("GND", "GND"), ("D10", "CS"), ("D11", "MOSI"), ("D13", "SCK"), ("D12", "MISO")]
    project = circuit(extras=[card], wires=[wire(f"w{i}", "mcu", board_pin, "card", pin)
                                           for i, (board_pin, pin) in enumerate(wiring)])
    bridge = Bridge()
    try:
        reply = bridge.command("load", target="uno", project=registry.engine_project(project), hex=image.read_text("ascii"))
        assert reply["type"] == "snapshot", reply
        result = bridge.command("run", cycles=250_000)
        values = result["projection"]["components"]["card"]["values"]
        assert values["blocksRead"] == values["blocksWritten"] == 1
    finally:
        bridge.close()


def test_imported_rtc_keeps_both_headers_and_responds_to_firmware(tmp_path):
    _write_symbols(tmp_path, "RTC_MODULE_3231", ("SCL", "SDA", "VCC", "GND", "GND", "VCC", "SDA", "SCL", "SQW", "32K"))
    registry = create_registry()
    library = ComponentLibrary(tmp_path / "components", registry)
    batch = prepare_kicad_folder(tmp_path, KiCadFootprintLibrary(tmp_path / "footprints"), None, library.models)
    kinds, _, issues = publish_kicad_folder(batch, library)
    assert not issues
    rtc = registry.create(kinds[0])
    rtc["id"] = "rtc"
    project = circuit(extras=[rtc], wires=[wire(f"w{i}", "mcu", board_pin, "rtc", pin)
                                          for i, (board_pin, pin) in enumerate((
                                              ("5V", "6"), ("GND", "5"), ("A4", "7"), ("A5", "8"), ("A4", "2"),
                                          ))])
    nets = build_nets(project, registry)
    for net in nets:
        pins = {end["pinId"] for end in net["endpoints"] if end["componentId"] == "rtc"}
        if "2" in pins:
            assert pins == {"2", "7"}
            break
    else:
        pytest.fail("The RTC's two SDA terminals did not share a logical net.")
    simulated = registry.engine_project(project)
    assert len(simulated["wires"]) == 4
    assert {item["to"]["pinId"] for item in simulated["wires"]} == {"SDA", "SCL", "VCC", "GND"}
    bridge = Bridge()
    try:
        assert bridge.load(fixture="native-i2c.hex", project=simulated)["type"] == "snapshot"
        snapshot = bridge.command("run", cycles=120_000)
        assert any(item["address"] == 0x68 and item["ack"] for item in snapshot["projection"]["i2c"])
    finally:
        bridge.close()
