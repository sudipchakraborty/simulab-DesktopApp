"""Verify that changing the sim model replaces its real pin and property controls."""

from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QGraphicsView, QInputDialog, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget, QToolButton, QVBoxLayout, QWidget)


def test_save_generates_an_id_when_name_has_no_ascii_slug_and_renames_in_place(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library)
    qtbot.addWidget(panel)
    panel.name.setText("प्रकाश")
    panel.save_button.click()
    kind, = library.designs
    panel.name.setText("Panel indicator")
    panel.save_button.click()
    assert panel.selected_kind == kind
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert {saved_kind: design.name for saved_kind, design in reopened.designs.items()} == {kind: "Panel indicator"}


def test_save_as_derives_distinct_safe_ids_and_leaves_source_untouched(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary, make_component_design
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    original = make_component_design("front-panel-led", "led", registry.get("led"))
    library.save(original)
    panel = ComponentEditorPanel(library, initial_kind=original.kind)
    qtbot.addWidget(panel)
    panel.name.setText("Unsaved source name")
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("CON", True))
    save_as = panel.findChild(QPushButton, "saveComponentDesignAs")
    assert save_as is not None
    save_as.click()
    first_copy = panel.selected_kind
    save_as.click()
    second_copy = panel.selected_kind
    assert len({original.kind, first_copy, second_copy}) == 3
    assert library.designs[original.kind] == original
    assert library.designs[first_copy].name == library.designs[second_copy].name == "CON"


def _preview_center(panel):
    bounds = QRectF(QPointF(), panel.preview.symbol_size())
    image = QImage(bounds.size().toSize(), QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    try:
        panel.preview.scene().render(painter, bounds, bounds)
    finally:
        painter.end()
    return image.pixelColor(int(bounds.center().x()), max(85, int(bounds.center().y() + 12)))


def _apply_drawing_edit(panel, edit):
    from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog

    def apply():
        dialog = panel.findChild(SymbolDrawingDialog)
        try:
            edit(dialog)
            dialog.accept()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, apply)
    panel.findChild(QPushButton, "editComponentDrawing").click()


def test_adding_drawing_overlay_keeps_native_glyph_after_save_and_reopen(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    original = make_component_design("panel-led", "led", registry.get("led"))
    library.save(original)
    panel = ComponentEditorPanel(library, initial_kind=original.kind)
    qtbot.addWidget(panel)
    before = _preview_center(panel)

    def draw(dialog):
        view = dialog.view
        size = view.symbol_size()
        for tool, first, last in (("Line", (.2, .25), (.5, .25)), ("Rectangle", (.65, .15), (.8, .3))):
            dialog.findChild(QToolButton, f"symbolTool{tool}").click()
            start = view.mapFromScene(QPointF(size.width() * first[0], size.height() * first[1]))
            end = view.mapFromScene(QPointF(size.width() * last[0], size.height() * last[1]))
            qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
            qtbot.mouseMove(view.viewport(), pos=end)
            qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

    _apply_drawing_edit(panel, draw)
    assert not panel.design().replace_model_glyph
    assert [shape.kind for shape in panel.design().artwork] == ["line", "rectangle"]
    assert _preview_center(panel) == before
    panel.save_button.click()
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    editor = ComponentEditorPanel(reopened, initial_kind=original.kind)
    qtbot.addWidget(editor)
    assert editor.design().artwork == panel.design().artwork
    assert _preview_center(editor) == before


def test_symbol_drawing_pin_length_is_applied_to_the_saved_component(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led")
    qtbot.addWidget(panel)
    panel.name.setText("Indicator")

    def resize_pin(dialog):
        pins = dialog.findChild(QComboBox, "symbolPinChoice")
        pins.setCurrentIndex(pins.findData("A"))
        dialog.findChild(QDoubleSpinBox, "symbolPinLength").setValue(1.25)

    _apply_drawing_edit(panel, resize_pin)
    panel.save_button.click()
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert {pin.pin_id: pin.lead_length for pin in reopened.designs["indicator"].pins} == {"A": 20, "K": None}


def test_dragging_a_pin_on_unnamed_drawing_saves_its_position_and_electrical_identity(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led")
    qtbot.addWidget(panel)

    def move_terminal(dialog):
        view = dialog.view
        assert view._symbol.component["label"] == ""
        size = view.symbol_size()
        start = view.mapFromScene(view._symbol.pins["A"].pos())
        end = view.mapFromScene(QPointF(size.width() * .35, size.height() * .7))
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), pos=end)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        assert dialog.pin_positions["A"] == (.35, .7)
        dialog.undo.click()
        assert not dialog.pin_positions
        dialog.redo.click()

    _apply_drawing_edit(panel, move_terminal)
    panel.name.setText("Moved terminal")
    panel.save_button.click()
    registry = create_registry()
    reopened = ComponentLibrary(tmp_path, registry)
    assert reopened.load() == []
    pin_a, pin_k = reopened.designs["moved-terminal"].pins
    assert (pin_a.pin_id, pin_a.side, pin_a.drawn_position) == ("A", "left", (.35, .7))
    assert pin_k.pin_id == "K" and pin_k.drawn_position is None
    assert registry.get("moved-terminal")["pins"][0]["drawnPinPosition"] == (.35, .7)


def test_component_selection_tracks_real_parts_and_builtin_edits_save_as_variants(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    built_in = registry.get("resistor")
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind="led")
    qtbot.addWidget(panel)
    selected = []
    panel.selection_changed.connect(selected.append)
    assert panel.selected_kind == "led"

    models = panel.findChild(QComboBox, "componentDesignModel")
    models.setCurrentIndex(models.findData("resistor"))
    assert panel.selected_kind == "resistor" and selected == ["resistor"]
    name = panel.findChild(QLineEdit, "componentDesignName")
    name.setText("Pending new model")
    assert panel.selected_kind == "resistor" and selected == ["resistor"]
    name.clear()
    entries = panel.findChild(QComboBox, "componentDesignEntry")
    entries.setCurrentIndex(entries.findData("resistor"))
    assert entries.currentData() == "resistor" and not models.isEnabled()
    assert panel.findChild(QPushButton, "saveComponentDesign").text() == "Save as Variant"
    name.setText("Panel resistor")
    number = panel.findChild(QLineEdit, "componentDesignProperty_resistanceOhms")
    number.setText("680")
    assert panel.selected_kind == "resistor"
    events = []
    panel.saved.connect(lambda kind: events.append(("saved", kind)))
    panel.selection_changed.connect(lambda kind: events.append(("selected", kind)))
    panel.findChild(QPushButton, "saveComponentDesign").click()
    assert panel.selected_kind == "panel-resistor"
    assert events == [("saved", "panel-resistor"), ("selected", "panel-resistor")]
    assert registry.get("resistor") == built_in
    assert registry.get("panel-resistor")["defaultProperties"]["resistanceOhms"] == 680

    name.setText("Updated panel resistor")
    panel.findChild(QPushButton, "saveComponentDesign").click()
    assert registry.get("panel-resistor")["name"] == "Updated panel resistor"
    assert events[-1] == ("saved", "panel-resistor")

    entries.setCurrentIndex(entries.findData("resistor"))
    name.setText("Panel resistor")
    panel.findChild(QPushButton, "saveComponentDesign").click()
    assert panel.selected_kind == "resistor"
    assert registry.get("panel-resistor")["name"] == "Updated panel resistor"
    assert "already saved" in panel.status.text()


def test_component_selection_declined_by_host_restores_both_selectors(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    requested = []

    def allow_selection(kind):
        requested.append(kind)
        return kind != "resistor"

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led", confirm_selection=allow_selection)
    qtbot.addWidget(panel)
    accepted = []
    panel.selection_changed.connect(accepted.append)
    models = panel.findChild(QComboBox, "componentDesignModel")
    entries = panel.findChild(QComboBox, "componentDesignEntry")

    models.setCurrentIndex(models.findData("resistor"))
    assert models.currentData() == panel.selected_kind == "led"
    entries.setCurrentIndex(entries.findData("resistor"))
    assert entries.currentData() == "" and panel.selected_kind == "led"
    assert requested == ["resistor", "resistor"] and not accepted
    entries.setCurrentIndex(entries.findData("switch"))
    assert requested[-1] == panel.selected_kind == "switch" and accepted == ["switch"]


def test_embedded_component_editor_preserves_or_saves_its_draft_on_close(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    host = QWidget()
    qtbot.addWidget(host)
    panel = ComponentEditorPanel(library, initial_kind="led", compact=True, parent=host)
    QVBoxLayout(host).addWidget(panel)
    host.resize(470, 690)
    host.show()

    assert panel.parentWidget() is host and not panel.isWindow()
    assert panel.width() < 500
    assert panel.confirm_close()
    name = panel.findChild(QLineEdit, "componentDesignName")
    name.setText("Panel LED")
    saved = []
    panel.saved.connect(saved.append)
    answers = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: next(answers))

    assert not panel.confirm_close()
    assert panel.design().name == "Panel LED" and not saved
    assert panel.confirm_close()
    assert saved == ["panel-led"] and library.designs["panel-led"] == panel.design()


def test_component_editor_switches_to_real_model_and_saves_pin_overrides(qtbot, tmp_path):
    from simulab_desktop.ui.component_editor import ComponentEditor
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    editor = ComponentEditor(library, initial_kind="led")
    qtbot.addWidget(editor)
    editor.show()
    try:
        models = editor.findChild(QComboBox, "componentDesignModel")
        assert models.currentData() == "led"
        models.setCurrentIndex(models.findData("resistor"))

        pins = editor.findChild(QTableWidget, "componentDesignPins")
        assert [pins.item(row, 0).text() for row in range(pins.rowCount())] == ["1", "2"]
        assert not pins.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable
        pins.item(0, 1).setText("Source")
        pins.cellWidget(0, 2).setCurrentIndex(pins.cellWidget(0, 2).findData("right"))
        editor.findChild(QLineEdit, "componentDesignProperty_resistanceOhms").setText("470.5")
        editor.findChild(QLineEdit, "componentDesignName").setText("Pull resistor")
        editor.findChild(QLineEdit, "componentDesignKind").setText("pull-resistor")
        qtbot.mouseClick(editor.findChild(QPushButton, "saveComponentDesign"), Qt.MouseButton.LeftButton)

        definition = registry.get("pull-resistor")
        assert definition["engineKind"] == "resistor"
        assert definition["pins"][0]["id"] == "1"
        assert definition["pins"][0]["label"] == "1"
        assert definition["pins"][0]["displayLabel"] == "Source"
        assert definition["pins"][0]["side"] == "right"
        assert registry.create("pull-resistor")["properties"]["resistanceOhms"] == 470.5
        assert not models.isEnabled()
    finally:
        editor.hide()


def test_editor_exposes_fixed_avr_clock_as_read_only(qtbot, tmp_path):
    from simulab_desktop.ui.component_editor import ComponentEditor
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry

    editor = ComponentEditor(ComponentLibrary(tmp_path, create_registry()), initial_kind="uno")
    qtbot.addWidget(editor)
    clock = editor.findChild(QLineEdit, "componentDesignProperty_clockHz")
    assert clock.text() == "16000000"
    assert clock.isReadOnly()


def test_led_variant_parameters_have_units_and_are_reloaded(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind="led-green")
    qtbot.addWidget(panel)
    assert panel.selected_kind == "led-green" and panel.design().model == "led"
    assert panel.design().properties["color"] == registry.get("led-green")["defaultProperties"]["color"]
    expected = {"forwardVoltageV": (2.1, "LED forward voltage (V)"),
                "forwardResistanceOhms": (12.5, "LED forward resistance (Ω)"),
                "minimumVisibleCurrentMa": (1.25, "Minimum visible current (mA)")}
    for key, (value, label) in expected.items():
        field = panel.findChild(QLineEdit, f"componentDesignProperty_{key}")
        assert panel.property_form.labelForField(field).text() == label
        assert field.toolTip() and not field.isReadOnly()
        field.setText(str(value))

    panel.findChild(QLineEdit, "componentDesignName").setText("Test LED")
    panel.findChild(QPushButton, "saveComponentDesign").click()
    assert registry.create("test-led")["properties"] == library.designs["test-led"].properties

    reloaded_registry = create_registry()
    reloaded = ComponentLibrary(tmp_path, reloaded_registry)
    reloaded.load()
    for key, (value, _label) in expected.items():
        assert reloaded_registry.create("test-led")["properties"][key] == value


def test_large_component_preview_can_zoom_scroll_and_refit(qtbot, tmp_path):
    from simulab_desktop.ui.component_editor import ComponentEditor
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry

    editor = ComponentEditor(ComponentLibrary(tmp_path, create_registry()), initial_kind="mega2560")
    qtbot.addWidget(editor)
    editor.resize(980, 680)
    editor.show()
    try:
        preview = editor.findChild(QGraphicsView, "componentDesignPreview")
        fit = editor.findChild(QPushButton, "fitComponentDesignPreview")
        initial_scale = preview.transform().m11()
        viewport = preview.viewport()
        position = viewport.rect().center()
        screen_position = viewport.mapToGlobal(position)

        def wheel(delta, modifiers):
            event = QWheelEvent(
                QPointF(position), QPointF(screen_position), QPoint(), QPoint(0, delta),
                Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False,
            )
            QApplication.sendEvent(viewport, event)

        wheel(720, Qt.KeyboardModifier.ControlModifier)
        zoomed_scale = preview.transform().m11()
        assert zoomed_scale > initial_scale
        assert preview.verticalScrollBar().maximum() > 0
        preview.verticalScrollBar().setValue(0)
        wheel(-120, Qt.KeyboardModifier.NoModifier)
        assert preview.verticalScrollBar().value() > 0
        editor.findChild(QLineEdit, "componentDesignName").setText("Revised Mega")
        assert preview.transform().m11() == zoomed_scale
        qtbot.mouseClick(fit, Qt.MouseButton.LeftButton)
        assert preview.transform().m11() == initial_scale
    finally:
        editor.hide()
