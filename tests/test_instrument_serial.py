from simulab_desktop.ui.panels import InstrumentPanel


def test_serial_monitor_sends_the_selected_line_ending(qtbot):
    panel = InstrumentPanel()
    qtbot.addWidget(panel)
    panel.set_project({"components": [{"id": "monitor", "kind": "serial-monitor", "label": "Serial"}]})
    assert panel.line_ending.currentData() == ""
    assert not panel.line_ending.isEnabled()

    panel.set_states({"monitor": {"connection": {"transmit": True}}})
    assert panel.line_ending.isEnabled()
    for index, expected in enumerate(("value", "value\n", "value\r", "value\r\n")):
        panel.line_ending.setCurrentIndex(index)
        panel.input.setText("value")
        with qtbot.waitSignal(panel.action_requested) as sent:
            panel.input.returnPressed.emit()
        assert sent.args == ["monitor", "send", expected]
        assert panel.input.text() == ""
