"""Exercise the native monitor's filtering and bounded capture view."""

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QPushButton, QTableView

from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.services.controller_runtime import ControllerImage, ControllerRuntimeGroup
from simulab_desktop.ui.bus_monitor import BusMonitor


def test_bus_monitor_filters_recent_read_only_transactions(qtbot):
    monitor = BusMonitor(capacity=2)
    qtbot.addWidget(monitor)
    monitor.show()
    monitor.ingest({"busMonitor": {
        "i2c": [
            {"timeUs": 1, "address": 0x24, "direction": "address", "bytes": [], "ack": False},
            {"timeUs": 3, "address": 0x68, "direction": "read", "bytes": [0x34], "ack": True},
        ],
        "spi": [{"timeUs": 2, "tx": 0xff, "rx": 0x92, "accepted": True}],
    }}, controller_id="uno-1")

    table = monitor.findChild(QTableView, "busMonitorTransactions")
    model = table.model()
    assert model.rowCount() == 2
    assert model.index(0, 1).data() == "uno-1"
    assert model.index(0, 4).data() == "FF"
    assert model.index(0, 5).data() == "92"
    assert model.index(1, 3).data() == "Read 0x68"
    assert model.index(1, 5).data() == "34"

    monitor.protocol.setCurrentIndex(monitor.protocol.findData("i2c"))
    assert model.rowCount() == 1
    assert model.index(0, 3).data() == "Read 0x68"
    monitor.findChild(QPushButton, "clearBusMonitor").click()
    assert model.rowCount() == 0


def test_controller_group_emits_each_live_bus_frame_with_its_owner(qtbot):
    registry = create_registry()
    board = registry.create("uno")
    identity = board["id"]
    circuit = registry.engine_project({"schemaVersion": "1.4.0", "name": "Bus capture", "components": [board], "wires": []})
    image = resource_path("firmware", "native-i2c.hex")
    group = ControllerRuntimeGroup()
    group.remember(identity, ControllerImage("uno", "hex", image.name, image.read_bytes()))
    owned_traffic = []
    group.bus_frame.connect(lambda owner, projection: owned_traffic.extend(
        (owner, event) for event in projection["busMonitor"]["i2c"]))
    try:
        group.prepare(identity, "Uno", circuit, frozenset({identity}), "maximum")
        qtbot.waitUntil(lambda: group.states().get(identity) == "ready", timeout=10000)
        group.command("run", cycles=120_000)
        qtbot.waitUntil(lambda: bool(owned_traffic), timeout=10000)
        assert {owner for owner, _ in owned_traffic} == {identity}
        assert any(event["direction"] == "address" and event["address"] == 0x68 and not event["ack"]
                   for _, event in owned_traffic)

        old_runtime = group._executions[identity].runtime
        old_traffic = tuple(owned_traffic)
        group.prepare(identity, "Uno", circuit, frozenset({identity}), "maximum", replace=True)
        old_runtime.message.emit({"type": "snapshot", "projection": {"busMonitor": {"i2c": [old_traffic[0][1]]}}})
        assert tuple(owned_traffic) == old_traffic
        qtbot.waitUntil(lambda: group.states().get(identity) == "ready", timeout=10000)
    finally:
        group.invalidate()
        group.deleteLater()
        QCoreApplication.sendPostedEvents(group, QEvent.Type.DeferredDelete)
