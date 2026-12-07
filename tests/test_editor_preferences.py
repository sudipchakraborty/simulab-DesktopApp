"""Exercise shared authoring preferences in real Qt widgets."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget


def test_default_unit_updates_open_and_new_grid_controls_without_changing_spacing(qtbot):
    from simulab_desktop.ui.editor_grid import EditorGridControls, EditorGridSettings
    from simulab_desktop.ui.editor_preferences import EditorPreferences

    preferences = EditorPreferences()
    settings = EditorGridSettings(spacing_mm=1.27, preferences=preferences)
    controls = EditorGridControls(settings, "test")
    qtbot.addWidget(controls)
    assert controls.resolution.currentText() == "1.27"
    preferences.set_unit("mil")
    assert controls.resolution.currentText() == "50"
    assert settings.spacing_mm == 1.27
    assert EditorGridSettings(preferences=preferences).unit == "mil"
    controls.units.setCurrentText("mm")
    assert preferences.unit == "mil"
    preferences.set_unit("mil")
    assert controls.units.currentText() == "mil"


def test_full_viewport_crosshair_yields_to_active_resize_and_hides_on_leave(qtbot):
    from simulab_desktop.ui.editor_preferences import CanvasCrosshair, EditorPreferences

    preferences = EditorPreferences()
    canvas = QWidget()
    canvas.resize(240, 160)
    qtbot.addWidget(canvas)
    crosshair = CanvasCrosshair(canvas, preferences)
    canvas.show()
    assert canvas.cursor().shape() == Qt.CursorShape.ArrowCursor

    preferences.set_cursor_mode("small")
    assert canvas.cursor().shape() == Qt.CursorShape.CrossCursor and not crosshair.isVisible()
    preferences.set_cursor_mode("large")
    point = QPointF(81, 57)
    move = QMouseEvent(QEvent.Type.MouseMove, point, canvas.mapToGlobal(point),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(canvas, move)
    assert crosshair.isVisible() and crosshair.geometry() == canvas.rect()
    assert canvas.cursor().shape() == Qt.CursorShape.BlankCursor
    image = canvas.grab().toImage()
    background = image.pixelColor(4, 4)
    ratio = image.devicePixelRatio()
    x, y = int(81 * ratio), int(57 * ratio)
    for test_x in (3, image.width() - 4):
        assert any(image.pixelColor(test_x, row) != background for row in range(y - 1, y + 2))
    for test_y in (3, image.height() - 4):
        assert any(image.pixelColor(column, test_y) != background for column in range(x - 1, x + 2))

    canvas.setCursor(Qt.CursorShape.SizeHorCursor)
    assert not crosshair.isVisible() and canvas.cursor().shape() == Qt.CursorShape.SizeHorCursor
    canvas.setCursor(Qt.CursorShape.ArrowCursor)
    assert crosshair.isVisible() and canvas.cursor().shape() == Qt.CursorShape.BlankCursor
    QApplication.sendEvent(canvas, QEvent(QEvent.Type.Leave))
    assert not crosshair.isVisible() and canvas.cursor().shape() != Qt.CursorShape.BlankCursor


def test_footprint_editors_adopt_the_app_unit_at_open_and_while_visible(qtbot, tmp_path):
    from simulab_desktop.footprints.geometry import KiCadPadGeometry
    from simulab_desktop.ui.editor_preferences import editor_preferences
    from simulab_desktop.ui.footprint_editor import FootprintEditorPanel
    from simulab_desktop.ui.kicad_pad_editor import KiCadPadEditor

    preferences = editor_preferences()
    previous = preferences.unit
    try:
        preferences.set_unit("mil")
        native = FootprintEditorPanel({}, directory=tmp_path)
        kicad = KiCadPadEditor((KiCadPadGeometry(0, "1", "rect", 1.27, 0, 2.54, 1.27, 0, "smd_front", 0, 0),))
        for editor in (native, kicad):
            qtbot.addWidget(editor)
            editor.show()
        assert native.grid_controls.units.currentText() == "mil"
        assert native.body_width.suffix() == " mil"
        assert kicad.grid_controls.units.currentText() == "mil"
        assert kicad.fields["x"].value() == 50
        preferences.set_unit("mm")
        assert native.body_width.suffix() == " mm"
        assert kicad.fields["x"].value() == 1.27
        assert not kicad.edits
    finally:
        preferences.set_unit(previous)
