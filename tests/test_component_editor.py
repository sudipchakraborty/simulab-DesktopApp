"""Verify that changing the sim model replaces its real pin and property controls."""

from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import (QApplication, QColorDialog, QComboBox, QDialog, QDoubleSpinBox, QGraphicsView, QInputDialog, QLabel, QLineEdit,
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


def _edit_and_close_drawing(panel, edit):
    from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog

    def close_drawing():
        dialog = panel.findChild(SymbolDrawingDialog)
        try:
            edit(dialog)
            if dialog.isVisible():
                assert dialog.close()
        finally:
            if dialog.isVisible():
                dialog.done(QDialog.DialogCode.Rejected)

    QTimer.singleShot(0, close_drawing)
    panel.findChild(QPushButton, "editComponentDrawing").click()


def test_save_drawing_without_closing_and_close_after_undo(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary, SymbolPrimitive, make_component_design
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    original = make_component_design("checkpoint-led", "led", registry.get("led"))
    library.save(original)
    panel = ComponentEditorPanel(library, initial_kind=original.kind)
    qtbot.addWidget(panel)
    panel.name.setText("Unsaved name edit")
    library_save = library.save
    checkpoints = []

    def track_save(draft, **kwargs):
        library_save(draft, **kwargs)
        checkpoints.append(draft.artwork)

    monkeypatch.setattr(library, "save", track_save)
    line = SymbolPrimitive("line", ((.2, .25), (.5, .25)))

    def edit(dialog):
        opening_artwork = dialog.artwork
        save = dialog.findChild(QPushButton, "symbolDrawingSave")
        close = dialog.findChild(QPushButton, "symbolDrawingClose")
        assert save.text() == "Save"
        assert save.geometry().right() < close.geometry().left()
        dialog.view.placed.emit(line)
        qtbot.mouseClick(save, Qt.MouseButton.LeftButton)
        assert dialog.isVisible()

        reopened = ComponentLibrary(tmp_path, create_registry())
        assert reopened.load() == []
        assert reopened.designs[original.kind].artwork == (*original.artwork, line)
        assert reopened.designs[original.kind].name == original.name
        qtbot.mouseClick(save, Qt.MouseButton.LeftButton)
        assert len(checkpoints) == 1

        dialog.undo.click()
        assert dialog.artwork == opening_artwork

    _edit_and_close_drawing(panel, edit)
    assert checkpoints == [(*original.artwork, line), original.artwork]
    assert panel.name.text() == "Unsaved name edit"
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert reopened.designs[original.kind].artwork == original.artwork


def test_save_new_named_symbol_mid_edit_and_continue_adding_pins(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led")
    qtbot.addWidget(panel)
    panel.name.setText("Checkpoint symbol")
    kind = panel.kind.text()
    pin_ids = tuple(pin.pin_id for pin in panel.design().pins)

    def edit(dialog):
        save = dialog.findChild(QPushButton, "symbolDrawingSave")
        assert not library.designs
        dialog.view.new_pin_placed.emit(QPointF(34, 45))
        first_pin, = dialog.added_pins
        qtbot.mouseClick(save, Qt.MouseButton.LeftButton)
        assert dialog.isVisible()
        reopened = ComponentLibrary(tmp_path, create_registry())
        assert reopened.load() == []
        assert set(reopened.designs) == {kind}
        assert tuple(pin.pin_id for pin in reopened.designs[kind].pins) == (*pin_ids, first_pin.pin_id)

        dialog.view.new_pin_placed.emit(QPointF(55, 62))
        assert len(dialog.added_pins) == 2

    _edit_and_close_drawing(panel, edit)
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert set(reopened.designs) == {kind}
    pins = reopened.designs[kind].pins
    assert tuple(pin.pin_id for pin in pins[:len(pin_ids)]) == pin_ids
    assert len(pins) == len({pin.pin_id for pin in pins}) == len(pin_ids) + 2


def test_drawing_close_retries_failed_save_and_keeps_unrelated_draft_changes(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary, SymbolPrimitive, make_component_design
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    original = make_component_design("panel-led", "led", registry.get("led"))
    library.save(original)
    panel = ComponentEditorPanel(library, initial_kind=original.kind)
    qtbot.addWidget(panel)
    panel.name.setText("Renamed panel LED")
    panel.description.setText("A pending description edit")
    save = library.save
    attempts = []

    def save_with_failure(draft, **kwargs):
        attempts.append(draft.kind)
        if len(attempts) == 1:
            raise OSError("Test library write failure")
        return save(draft, **kwargs)

    monkeypatch.setattr(library, "save", save_with_failure)
    line = SymbolPrimitive("line", ((.2, .25), (.5, .25)))

    def edit(dialog):
        dialog.view.placed.emit(line)
        assert not dialog.close()
        assert dialog.isVisible() and line in dialog.artwork
        assert library.designs[original.kind] == original
        error = dialog.findChild(QLabel, "symbolDrawingSaveError")
        assert error.isVisible() and "Test library write failure" in error.text()
        close = dialog.findChild(QPushButton, "symbolDrawingClose")
        assert close.text() == "Close"
        qtbot.mouseClick(close, Qt.MouseButton.LeftButton)
        assert not dialog.isVisible()

    _edit_and_close_drawing(panel, edit)
    assert attempts == [original.kind, original.kind]
    assert panel.name.text() == "Renamed panel LED"
    assert panel.description.text() == "A pending description edit"
    assert panel.design().artwork == (*original.artwork, line)
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    stored = reopened.designs[original.kind]
    assert (stored.name, stored.description) == (original.name, original.description)
    assert stored.artwork == (*original.artwork, line)


def test_rebuild_component_from_geometry_and_save_to_library(qtbot, tmp_path):
    from PySide6.QtWidgets import QFontComboBox

    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), initial_kind="led")
    qtbot.addWidget(panel)
    panel.show()
    selected_families = []

    def edit(dialog):
        qtbot.waitExposed(dialog)
        view = dialog.view
        original_shapes = dialog.shapes.count()
        endpoints = {pin_id: view.pin_endpoint(pin_id) for pin_id in view.pin_ids()}
        dialog.findChild(QToolButton, "symbolSelectAll").click()
        assert len(dialog.shapes.selectedItems()) == original_shapes
        dialog.remove.click()
        assert not dialog.artwork and not view.has_body
        assert dialog.shapes.count() == 0
        dialog.undo.click()
        assert dialog.shapes.count() == original_shapes and view.has_body
        dialog.redo.click()

        view.zoom_by(.5)
        view.set_snap(False)
        size = view.symbol_size()
        viewport = view.viewport()
        for tool, start, end in (("Rectangle", (-.2, .24), (.72, .76)), ("Text", (-.15, .02), (.7, .2))):
            dialog.findChild(QToolButton, f"symbolTool{tool}").click()
            first, last = (view.mapFromScene(QPointF(x * size.width(), y * size.height())) for x, y in (start, end))
            assert viewport.rect().contains(first) and viewport.rect().contains(last)
            qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=first)
            qtbot.mouseMove(viewport, pos=last)
            qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=last)
        assert [shape.kind for shape in dialog.artwork] == ["rectangle", "text"]
        assert all(shape.points[0][0] < 0 for shape in dialog.artwork)
        assert {pin_id: view.pin_endpoint(pin_id) for pin_id in view.pin_ids()} == endpoints

        field = dialog.findChild(QLineEdit, "symbolShapeText")
        field.setText("Indicator")
        qtbot.keyClick(field, Qt.Key.Key_Return)
        picker = dialog.text_font.findChild(QFontComboBox)
        if picker.count():
            picker.setCurrentFont(QFont(picker.itemText(picker.count() - 1)))
            picker.activated.emit(picker.currentIndex())
            selected_families.append(picker.currentFont().family())
            assert dialog.artwork[-1].font_family == selected_families[-1]

    _edit_and_close_drawing(panel, edit)
    assert not panel.library.designs
    panel.name.setText("Geometry LED")
    panel.kind.setText("geometry-led")
    panel.save_button.click()
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    saved = reopened.designs["geometry-led"]
    assert saved.shape == "none" and saved.model == "led"
    assert [shape.kind for shape in saved.artwork] == ["rectangle", "text"]
    assert saved.artwork[-1].text == "Indicator"
    assert saved.artwork[-1].font_family == (selected_families[-1] if selected_families else "")
    assert [pin.pin_id for pin in saved.pins] == ["A", "K"]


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

    _edit_and_close_drawing(panel, draw)
    assert not panel.design().replace_model_glyph
    assert [shape.kind for shape in panel.design().artwork] == ["line", "rectangle"]
    assert _preview_center(panel) == before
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

    _edit_and_close_drawing(panel, resize_pin)
    panel.save_button.click()
    reopened = ComponentLibrary(tmp_path, create_registry())
    assert reopened.load() == []
    assert {pin.pin_id: pin.lead_length for pin in reopened.designs["indicator"].pins} == {"A": 20, "K": None}


def test_grouped_controller_drawing_edits_pin_caption_without_remapping_pcb_pads(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.canvas import CircuitScene
    from simulab_desktop.ui.component_editor import ComponentEditorPanel
    from simulab_desktop.ui.schematic_export import snapshot_schematic_sheet

    registry = create_registry()
    original_pins = registry.get(GROUPED_N16R8_KIND)["pins"]
    physical_pins = {pin["id"]: pin["padNumber"] for pin in original_pins if "padNumber" in pin}
    pin_id = next(iter(physical_pins))
    caption_offsets = {"number": (-35.0, -13.0), "name": (7.0, 2.0)}
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind=GROUPED_N16R8_KIND)
    qtbot.addWidget(panel)
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#336699"))

    def edit_pin(dialog):
        endpoint = QPointF(*dialog.view.pin_endpoint(pin_id))
        qtbot.mouseClick(dialog.view.viewport(), Qt.MouseButton.LeftButton, pos=dialog.view.mapFromScene(endpoint))
        assert dialog.properties.text() == "Terminal properties"
        for object_name, value in (("symbolPinName", "Edited 3V3"), ("symbolPinDisplayNumber", "VCC-1")):
            field = dialog.findChild(QLineEdit, object_name)
            field.setText(value)
            field.setModified(True)
            qtbot.keyClick(field, Qt.Key.Key_Return)
        dialog.findChild(QDoubleSpinBox, "symbolPinNameSize").setValue(12)
        lead_color = dialog.findChild(QPushButton, "symbolPinStroke")
        assert lead_color.visibleRegion().contains(lead_color.rect().center())
        qtbot.mouseClick(lead_color, Qt.MouseButton.LeftButton)
        dialog.findChild(QDoubleSpinBox, "symbolPinStrokeWidth").setValue(.25)
        dialog.undo.click()
        assert dialog.pin_appearance[pin_id].width is None
        assert dialog.properties.text() == "Terminal properties"
        dialog.redo.click()
        assert dialog.pin_appearance[pin_id].width == 4
        position_y = dialog.findChild(QDoubleSpinBox, "symbolPinEndpointY")
        position_y.setValue(position_y.value() + .5)
        x, y = dialog.view.pin_endpoint(pin_id)
        assert abs(x - endpoint.x()) < .0001 and abs(y - endpoint.y() - 8) < .0001
        for role, offset in caption_offsets.items():
            dialog.view.pin_caption_moved.emit(pin_id, role, offset)
        assert dialog.view.pin_endpoint(pin_id) == (x, y)
        reset_name = next(button for button in dialog.findChildren(QToolButton)
                          if button.accessibleName() == "Reset name position")
        assert reset_name.isEnabled()
        reset_name.click()
        assert dialog.pin_appearance[pin_id].name_offset is None
        assert dialog.pin_appearance[pin_id].number_offset == caption_offsets["number"]
        assert not reset_name.isEnabled()
        dialog.undo.click()
        assert dialog.pin_appearance[pin_id].name_offset == caption_offsets["name"]

    _edit_and_close_drawing(panel, edit_pin)
    panel.name.setText("Grouped styled copy")
    panel.kind.setText("grouped-styled-copy")
    panel.save_variant_button.click()
    reloaded_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reloaded_registry)
    assert reopened.load() == []
    saved = next(pin for pin in reopened.designs["grouped-styled-copy"].pins if pin.pin_id == pin_id)
    assert saved.label == "Edited 3V3"
    assert saved.appearance.number == "VCC-1"
    assert saved.appearance.label_size == 12
    assert saved.appearance.width == 4
    assert saved.appearance.stroke == "#336699"
    assert saved.appearance.number_offset == caption_offsets["number"]
    assert saved.appearance.name_offset == caption_offsets["name"]
    assert saved.drawn_position is not None
    pins = reloaded_registry.get("grouped-styled-copy")["pins"]
    assert {pin["id"]: pin["padNumber"] for pin in pins if "padNumber" in pin} == physical_pins
    assert len(physical_pins) == 44

    component = reloaded_registry.create("grouped-styled-copy")
    component["properties"]["showPinLabels"] = True
    scene = CircuitScene(reloaded_registry)
    scene.set_project({"schemaVersion": "1.4.0", "name": "Caption positions", "components": [component], "wires": []})
    placed = scene.parts[component["id"]]
    captions = {role: item for key, role, item in placed.editable_pin_caption_parts() if key == pin_id}
    assert captions["number"].text() == "VCC-1"
    assert captions["name"].text() == "Edited 3V3"
    assert captions["number"].sceneBoundingRect().center().y() < placed.pins[pin_id].scenePos().y()
    export_scene = snapshot_schematic_sheet(scene, show_grid=False)
    exported = export_scene.parts[component["id"]]
    assert {role: item.sceneBoundingRect() for key, role, item in exported.editable_pin_caption_parts()
            if key == pin_id} == {role: item.sceneBoundingRect() for role, item in captions.items()}


def test_virtual_pin_caption_offsets_survive_drawing_close_and_library_reload(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.canvas import ComponentItem
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind=GROUPED_N16R8_KIND)
    qtbot.addWidget(panel)
    offsets = {"DEBUG": (-18.5, 12.0), "CONSOLE": (23.0, -7.5)}

    def edit_captions(dialog):
        for pin_id, offset in offsets.items():
            dialog.view.pin_caption_moved.emit(pin_id, "name", offset)

    _edit_and_close_drawing(panel, edit_captions)

    reloaded_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reloaded_registry)
    assert reopened.load() == []
    design = reopened.designs[GROUPED_N16R8_KIND]
    assert {pin.pin_id: pin.appearance.name_offset for pin in design.pins if pin.pin_id in offsets} == offsets

    def rendered(source):
        component = source.create(GROUPED_N16R8_KIND)
        component["properties"]["showPinLabels"] = True
        return ComponentItem(component, source.get(GROUPED_N16R8_KIND), None, split_pin_captions=True)

    original, saved = rendered(create_registry()), rendered(reloaded_registry)
    for pin_id, offset in offsets.items():
        assert saved.pins[pin_id].pos() == original.pins[pin_id].pos()
        assert saved.pins[pin_id].definition["electricalType"] == original.pins[pin_id].definition["electricalType"]
        old_position, new_position = (
            next(caption.scenePos() for identity, role, caption in part.editable_pin_caption_parts()
                 if identity == pin_id and role == "name") for part in (original, saved)
        )
        assert new_position == old_position + QPointF(*offset)


def test_grouped_controller_outline_and_group_line_have_independent_visible_colors(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.canvas import CircuitScene
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), initial_kind=GROUPED_N16R8_KIND)
    qtbot.addWidget(panel)
    panel.show()
    body_point = QPointF(100, 40)
    group_point = QPointF(180, 129)
    body_color, group_color = QColor("#d51154"), QColor("#13812b")
    colors = iter((body_color, group_color))
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: next(colors))

    def distance_from_color(image, point, target):
        x, y = point.x(), point.y()
        pixels = (image.pixelColor(x + dx, y + dy) for dx in range(-2, 3) for dy in range(-2, 3))
        return min(abs(c.red() - target.red()) + abs(c.green() - target.green()) + abs(c.blue() - target.blue())
                   for c in pixels)

    def color_lines(dialog):
        view = dialog.view
        swatch = dialog.findChild(QPushButton, "symbolShapeStroke")

        def select_line(point):
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(point))
            assert swatch.accessibleName() == "Line color"
            assert swatch.visibleRegion().contains(swatch.rect().center())

        def snapshot():
            return view.viewport().grab().toImage()

        def sample(image, scene_point, color):
            return distance_from_color(image, (view.mapFromScene(scene_point) * image.devicePixelRatio()), color)

        select_line(body_point)
        assert dialog.properties.text() == "Symbol body properties"
        before = snapshot()
        qtbot.mouseClick(swatch, Qt.MouseButton.LeftButton)
        after_body = snapshot()
        assert sample(after_body, body_point, body_color) < sample(before, body_point, body_color)
        assert sample(after_body, group_point, body_color) == sample(before, group_point, body_color)

        select_line(group_point)
        index = dialog.shapes.currentRow()
        assert dialog.artwork[index].kind == "polyline" and not dialog.artwork[index].stroke
        before_group = snapshot()
        qtbot.mouseClick(swatch, Qt.MouseButton.LeftButton)
        assert sample(snapshot(), group_point, group_color) < sample(before_group, group_point, group_color)
        assert dialog.artwork[index].stroke == group_color.name()
        assert dialog.body_style["bodyOutlineColor"] == body_color.name()

    _edit_and_close_drawing(panel, color_lines)
    panel.name.setText("Grouped outline colors")
    panel.kind.setText("grouped-outline-colors")
    panel.save_variant_button.click()

    reloaded = create_registry()
    assert ComponentLibrary(tmp_path, reloaded).load() == []
    definition = reloaded.get("grouped-outline-colors")["symbol"]
    assert definition["bodyOutlineColor"] == body_color.name()
    assert any(art.get("stroke") == group_color.name() for art in definition["artwork"])
    scene = CircuitScene(reloaded)
    placed = reloaded.create("grouped-outline-colors", 40, 40)
    scene.set_project({**scene.project, "components": [placed]})
    image = QImage(1300, 1700, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        scene.render(painter, QRectF(image.rect()), QRectF(0, 0, 650, 850))
    finally:
        painter.end()
    for sample_point, color in ((body_point, body_color), (group_point, group_color)):
        point = (scene.parts[placed["id"]].mapToScene(sample_point) * 2).toPoint()
        assert distance_from_color(image, point, color) == 0


def test_dragging_a_pin_on_unnamed_drawing_saves_its_position_and_electrical_identity(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.component_editor import ComponentEditorPanel
    from simulab_desktop.ui.editor_preferences import EditorPreferences

    library = ComponentLibrary(tmp_path, create_registry())
    panel = ComponentEditorPanel(library, initial_kind="led", preferences=EditorPreferences())
    qtbot.addWidget(panel)
    expected = None

    def move_terminal(dialog):
        nonlocal expected
        view = dialog.view
        assert view._symbol.component["label"] == ""
        size = view.symbol_size()
        start = view.mapFromScene(view._symbol.pins["A"].pos())
        spacing = panel.grid_settings.schematic_grid.spacing
        end = view.mapFromScene(QPointF(4 * spacing, 6 * spacing))
        expected = (round(4 * spacing / size.width(), 6), round(6 * spacing / size.height(), 6))
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), pos=end)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        assert dialog.pin_positions["A"] == expected
        dialog.undo.click()
        assert not dialog.pin_positions
        dialog.redo.click()

    _edit_and_close_drawing(panel, move_terminal)
    panel.name.setText("Moved terminal")
    panel.save_button.click()
    registry = create_registry()
    reopened = ComponentLibrary(tmp_path, registry)
    assert reopened.load() == []
    pin_a, pin_k = reopened.designs["moved-terminal"].pins
    assert (pin_a.pin_id, pin_a.side, pin_a.drawn_position) == ("A", "left", expected)
    assert pin_k.pin_id == "K" and pin_k.drawn_position is None
    assert registry.get("moved-terminal")["pins"][0]["drawnPinPosition"] == expected


def test_expanded_controller_symbol_body_round_trips_at_60_by_80_mm(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.component_editor import ComponentEditorPanel

    registry = create_registry()
    original = registry.get(GROUPED_N16R8_KIND)
    pads = {pin["id"]: pin["padNumber"] for pin in original["pins"] if "padNumber" in pin}
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), initial_kind=GROUPED_N16R8_KIND)
    qtbot.addWidget(panel)
    original_endpoints = {}

    def resize(dialog):
        dialog.shapes.setCurrentRow(dialog.shapes.count() - 1)
        assert dialog.properties.text() == "Symbol body properties"
        for pin_id in dialog.view.pin_ids():
            original_endpoints[pin_id] = dialog.view.pin_endpoint(pin_id)
        dialog.findChild(QDoubleSpinBox, "symbolShapeWidth").setValue(60)
        dialog.findChild(QDoubleSpinBox, "symbolShapeHeight").setValue(80)
        assert dialog.frame_size == (1000, 1360)

    _edit_and_close_drawing(panel, resize)
    panel.name.setText("Expanded grouped symbol")
    panel.kind.setText("expanded-grouped-symbol")
    panel.save_variant_button.click()

    restored_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, restored_registry)
    assert reopened.load() == []
    saved = reopened.designs["expanded-grouped-symbol"]
    left, top, right, bottom = saved.body_bounds
    assert abs((right - left) * saved.width - 960) < .0001
    assert abs((bottom - top) * saved.height - 1280) < .0001
    for pin in saved.pins:
        x, y = pin.drawn_position
        before_x, before_y = original_endpoints[pin.pin_id]
        assert abs(x * saved.width - before_x) < .0001 and abs(y * saved.height - before_y) < .0001
    assert {pin["id"]: pin["padNumber"] for pin in restored_registry.get(saved.kind)["pins"] if "padNumber" in pin} == pads


def test_boxed_controller_pins_save_as_one_move_without_remapping_pads(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.component_editor import ComponentEditorPanel
    from simulab_desktop.ui.editor_preferences import EditorPreferences

    registry = create_registry()
    source = registry.get(GROUPED_N16R8_KIND)
    pad_map = {pin["id"]: pin["padNumber"] for pin in source["pins"] if "padNumber" in pin}
    selected = {pin_id for pin_id, pad in pad_map.items() if pad in ("1", "2", "3")}
    other = next(pin_id for pin_id, pad in pad_map.items() if pad == "4")
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind=GROUPED_N16R8_KIND, preferences=EditorPreferences())
    qtbot.addWidget(panel)

    def edit(dialog):
        view = dialog.view
        viewport = view.viewport()
        view.zoom_by(.8)
        original_positions = dialog.pin_positions
        original_artwork = dialog.artwork
        original_endpoints = {pin_id: QPointF(*view.pin_endpoint(pin_id)) for pin_id in (*selected, other)}

        def drag(start, end):
            first, last = view.mapFromScene(QPointF(*start)), view.mapFromScene(QPointF(*end))
            assert viewport.rect().contains(first) and viewport.rect().contains(last)
            qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=first)
            qtbot.mouseMove(viewport, pos=last)
            qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=last)

        drag((-46, 47), (-8, 110))
        assert dialog.properties.text() == "3 pins selected"
        assert not dialog.shapes.selectedItems()
        assert not dialog.undo.isEnabled()

        # Pad 1 lands just beyond the DEBUG marker. Virtual terminals have no lead extension.
        drag((-20, 80), (161, 801))
        delta = QPointF(180, 720)
        for pin_id in selected:
            actual = QPointF(*view.pin_endpoint(pin_id))
            assert (actual - original_endpoints[pin_id] - delta).manhattanLength() < .001
        assert QPointF(*view.pin_endpoint(other)) == original_endpoints[other]
        assert dialog.artwork == original_artwork
        assert dialog.properties.text() == "3 pins selected"

        moved = dialog.pin_positions
        dialog.undo.click()
        assert dialog.pin_positions == original_positions
        assert dialog.properties.text() == "3 pins selected"
        assert not dialog.undo.isEnabled()
        dialog.redo.click()
        assert dialog.pin_positions == moved

    _edit_and_close_drawing(panel, edit)
    panel.name.setText("Grouped shifted pins")
    panel.kind.setText("grouped-shifted-pins")
    panel.save_variant_button.click()

    new_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, new_registry)
    assert reopened.load() == []
    saved = reopened.designs["grouped-shifted-pins"]
    assert {pin.pin_id for pin in saved.pins if pin.drawn_position is not None} == selected
    pins = new_registry.get(saved.kind)["pins"]
    assert {pin["id"]: pin["padNumber"] for pin in pins if "padNumber" in pin} == pad_map


def test_symbol_origin_pin_placement_and_typed_positions_round_trip(qtbot, tmp_path):
    from simulab_desktop.components import ComponentLibrary
    from simulab_desktop.components.design import PinAppearance
    from simulab_desktop.components.symbol_defaults import NEW_PIN_LEAD_LENGTH, new_pin_appearance
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.variants import GROUPED_N16R8_KIND
    from simulab_desktop.ui.component_editor import ComponentEditorPanel
    from simulab_desktop.ui.editor_preferences import EditorPreferences

    registry = create_registry()
    original = registry.get(GROUPED_N16R8_KIND)
    pad_ids = {pin["id"]: pin["padNumber"] for pin in original["pins"] if "padNumber" in pin}
    pin_id = next(pin for pin, number in pad_ids.items() if number == "1")
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind=GROUPED_N16R8_KIND, preferences=EditorPreferences())
    qtbot.addWidget(panel)

    def edit_drawing(dialog):
        view = dialog.view
        viewport = view.viewport()

        def choose(tool):
            qtbot.mouseClick(dialog.findChild(QToolButton, f"symbolTool{tool}"), Qt.MouseButton.LeftButton)

        def canvas_click(x, y):
            qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(x, y)))

        def enter(field, value):
            assert field.isEnabled()
            field.setFocus()
            field.selectAll()
            qtbot.keyClicks(field, value)
            qtbot.keyClick(field, Qt.Key.Key_Return)
            assert dialog.isVisible()

        choose("Origin")
        canvas_click(160, 160)
        assert (view.origin - QPointF(160, 160)).manhattanLength() < .001
        dialog.undo.click()
        assert view.origin.isNull()
        dialog.redo.click()
        assert (view.origin - QPointF(160, 160)).manhattanLength() < .001

        choose("Pin")
        dialog.pin_choice.setCurrentIndex(dialog.pin_choice.findData(pin_id))
        canvas_click(80, 80)
        assert (QPointF(*view.pin_endpoint(pin_id)) - QPointF(80, 80)).manhattanLength() < .001
        assert dialog.findChild(QToolButton, "symbolToolPin").isChecked()
        choose("Select")
        canvas_click(80, 80)
        assert dialog.pin_choice.currentData() == pin_id
        x = dialog.findChild(QDoubleSpinBox, "symbolPinEndpointX")
        y = dialog.findChild(QDoubleSpinBox, "symbolPinEndpointY")
        assert abs(x.value() + 5) < .001 and abs(y.value() + 5) < .001
        enter(x, "-4")
        enter(y, "-3")
        assert (QPointF(*view.pin_endpoint(pin_id)) - QPointF(96, 112)).manhattanLength() < .001

        choose("Text")
        start = view.mapFromScene(QPointF(200, 200))
        finish = view.mapFromScene(QPointF(320, 240))
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(viewport, pos=finish)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=finish)
        before = dialog.artwork[-1]
        assert before.kind == "text"
        choose("Select")
        canvas_click(260, 218)
        assert dialog.properties.text() == "Text properties"
        enter(dialog.x, "2")
        enter(dialog.y, "3")
        after = dialog.artwork[-1]
        size = view.symbol_size()
        assert abs(after.points[0][0] * size.width() - 192) < .001
        assert abs(after.points[0][1] * size.height() - 208) < .001
        for axis in range(2):
            assert abs((after.points[1][axis] - after.points[0][axis]) -
                       (before.points[1][axis] - before.points[0][axis])) < .000002

    _edit_and_close_drawing(panel, edit_drawing)
    panel.name.setText("Grouped layout datum")
    panel.kind.setText("grouped-layout-datum")
    panel.save_variant_button.click()

    restored_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, restored_registry)
    assert reopened.load() == []
    saved = reopened.designs["grouped-layout-datum"]
    symbol = restored_registry.get(saved.kind)["symbol"]
    assert symbol["drawingOrigin"] == saved.drawing_origin == (round(160 / saved.width, 8), round(160 / saved.height, 8))
    pin = next(pin for pin in saved.pins if pin.pin_id == pin_id)
    assert pin.lead_length == NEW_PIN_LEAD_LENGTH
    assert pin.appearance == new_pin_appearance(PinAppearance())
    pin_x, pin_y = pin.drawn_position
    assert abs(pin_x * saved.width - 96) < .001 and abs(pin_y * saved.height - 112) < .001
    text_x, text_y = saved.artwork[-1].points[0]
    assert abs(text_x * saved.width - 192) < .001 and abs(text_y * saved.height - 208) < .001
    assert {pin["id"]: pin["padNumber"] for pin in restored_registry.get(saved.kind)["pins"] if "padNumber" in pin} == pad_ids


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
    assert panel.save_button.text() == "Save"
    assert panel.save_variant_button.text() == "Save as Variant"
    name.setText("Panel resistor")
    number = panel.findChild(QLineEdit, "componentDesignProperty_resistanceOhms")
    number.setText("680")
    assert panel.selected_kind == "resistor"
    events = []
    panel.saved.connect(lambda kind: events.append(("saved", kind)))
    panel.selection_changed.connect(lambda kind: events.append(("selected", kind)))
    panel.save_variant_button.click()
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
    panel.save_variant_button.click()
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
    panel.save_variant_button.click()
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
