"""Exercise native component placement and stand-alone circuit controls."""

from copy import deepcopy

from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent

from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_bicolour_library_models_drop_onto_canvas_with_exact_wiring_pins(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        window.library.search.setText("bi-colour")
        models = {
            "led-bicolor-antiparallel": {"1", "2"},
            "led-bicolor-common-cathode": {"G", "R", "K"},
            "led-bicolor-common-anode": {"A", "G", "R"},
        }
        for number, (kind, pins) in enumerate(models.items(), 1):
            row = window.library._rows[kind]
            assert not row.isHidden() and row.parent().text(0) == "OPTOELECTRONICS"
            mime = QMimeData()
            mime.setData("application/x-simulab-component", row.data(0, Qt.ItemDataRole.UserRole).encode())
            drop = QDropEvent(QPointF(70 + 120 * number, 150), Qt.DropAction.CopyAction, mime,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            window.view.dropEvent(drop)
            assert drop.isAccepted()
            placed = next(part for part in window.project["components"] if part["kind"] == kind)
            assert placed["properties"]["designator"] == f"L{number}"
            item = window.scene.parts[placed["id"]]
            assert set(item.pins) == pins
            artwork = registry.get(kind)["symbol"]["artwork"]
            assert {shape["channel"] for shape in artwork if "channel" in shape} == {"R", "G"}
            endpoints = [
                QPointF(x * item.width, y * item.height)
                for shape in artwork if shape["kind"] in {"line", "polyline"}
                for x, y in (shape["points"][0], shape["points"][-1])
            ]
            for pin in pins:
                inner, _, _ = item.editable_pin_lead(pin)
                assert min((inner - endpoint).manhattanLength() for endpoint in endpoints) < 0.01
    finally:
        window.dirty = False
        window.close()


def test_run_lights_common_anode_led_wired_to_5v_and_ground_symbols(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        supply = registry.create("power-5v", 100, 160)
        resistor = registry.create("resistor-zigzag", 270, 160)
        resistor["properties"]["resistanceOhms"] = 220
        led = registry.create("led-bicolor-common-anode", 460, 150)
        ground = registry.create("power-ground", 630, 245)
        project = {**window.project, "components": [supply, resistor, led, ground]}
        for first, first_pin, second, second_pin in (
            (supply, "P", resistor, "1"), (resistor, "2", led, "A"),
            (led, "G", led, "R"), (led, "R", ground, "P"),
        ):
            project = connect(project, {"componentId": first["id"], "pinId": first_pin},
                              {"componentId": second["id"], "pinId": second_pin}, registry)
        window.commit_project(project)
        window.run_action.trigger()
        qtbot.waitUntil(lambda: window.runtime_owner == "bench" and window.runtime_state == "running", timeout=5000)
        item = window.scene.parts[led["id"]]
        qtbot.waitUntil(lambda: item.lit is True, timeout=3000)
        channels = item.state["values"]["channels"]
        assert channels["R"]["lit"] is True and channels["R"]["forwardCurrentMa"] > 10
        assert channels["G"]["lit"] is False
        assert window.run_action.text() == "Run"
    finally:
        window.dirty = False
        window.close()


def test_run_circuit_uses_boardless_solver_without_a_lab_instrument(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        supply, resistor, led, button = (
            registry.create(kind, x, y)
            for kind, x, y in (("dc-supply", 175, 200), ("resistor", 390, 95),
                               ("led", 620, 200), ("switch-push-to-on", 375, 370))
        )
        supply["properties"]["voltage"] = 5
        project = {**window.project, "components": [supply, resistor, led, button]}
        for first, first_pin, second, second_pin in (
            (supply, "POS", resistor, "1"), (resistor, "2", led, "A"),
            (led, "K", button, "2"), (button, "1", supply, "NEG"),
        ):
            project = connect(project, {"componentId": first["id"], "pinId": first_pin},
                              {"componentId": second["id"], "pinId": second_pin}, registry)
        window.commit_project(project)
        assert window.run_action.text() == "Run"
        window.run_action.trigger()
        qtbot.waitUntil(lambda: window.runtime_owner == "bench" and window.runtime_state == "running", timeout=5000)
        window.view.fit_circuit()
        item = window.scene.parts[led["id"]]
        button_item = window.scene.parts[button["id"]]
        position = window.view.mapFromScene(button_item.actuator.sceneBoundingRect().center())
        qtbot.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        try:
            qtbot.waitUntil(lambda: item.lit is True, timeout=3000)
        finally:
            qtbot.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        qtbot.waitUntil(lambda: not item.lit, timeout=3000)
        assert window.runtime_state == "running"
        session = window.runtime.session
        window.scene.caption_moved.emit(led["id"], "legendOffset", {"x": 27, "y": -14})
        window.scene.select_components([led["id"]])
        window._canvas_command("rotate_ccw")
        window._canvas_command("flip_horizontal")
        edited = next(part for part in window.project["components"] if part["id"] == led["id"])
        assert edited["properties"]["legendOffsetX"] == 27
        assert edited["properties"]["legendOffsetY"] == -14
        assert edited["rotation"] == 270 and edited["properties"]["flipVertical"] is True
        assert window.runtime.session == session and window.runtime_state == "running"
        window.undo()
        assert "flipVertical" not in next(part for part in window.project["components"]
                                          if part["id"] == led["id"])["properties"]
    finally:
        window.dirty = False
        window.close()


def test_dc_supply_lights_led_while_button_is_held_without_firmware(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    window.activateWindow()
    try:
        supply = registry.create("dc-supply", 130, 175)
        supply["properties"]["voltage"] = 5
        resistor = registry.create("resistor-zigzag", 365, 55)
        led = registry.create("led-green", 650, 175)
        button = registry.create("switch-push-to-on", 365, 335)
        project = {**window.project, "components": [supply, resistor, led, button]}
        for first, first_pin, second, second_pin in (
            (supply, "POS", resistor, "1"),
            (resistor, "2", led, "A"),
            (led, "K", button, "2"),
            (button, "1", supply, "NEG"),
        ):
            project = connect(project, {"componentId": first["id"], "pinId": first_pin},
                              {"componentId": second["id"], "pinId": second_pin}, registry)
        with qtbot.waitSignal(window.dc_preview.updated, timeout=4000):
            window.commit_project(project)
        committed = deepcopy(window.project)
        window.view.fit_circuit()
        item = window.scene.parts[led["id"]]
        cap = window.scene.parts[button["id"]].actuator
        location = window.view.mapFromScene(cap.sceneBoundingRect().center())
        assert not item.lit
        gesture = []
        window.scene.device_toggled.connect(lambda part_id, pressed: gesture.append((part_id, pressed)))
        qtbot.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton, pos=location)
        try:
            assert gesture == [(button["id"], True)]
            qtbot.waitUntil(lambda: item.lit is True, timeout=4000)
            assert window.runtime_owner is None
            assert window.project == committed
        finally:
            qtbot.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton, pos=location)
        assert gesture[-1] == (button["id"], False)
        qtbot.waitUntil(lambda: not item.lit, timeout=4000)
        assert window.project == committed
    finally:
        window.dirty = False
        window.close()
