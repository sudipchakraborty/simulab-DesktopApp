"""Exercise shared authoring preferences in real Qt widgets."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget


def test_autosave_interval_validates_saved_minutes_and_notifies_open_editors(qtbot):
    from simulab_desktop.ui.editor_preferences import DEFAULT_AUTOSAVE_MINUTES, EditorPreferences

    preferences = EditorPreferences()
    assert preferences.autosave_minutes == DEFAULT_AUTOSAVE_MINUTES
    with qtbot.waitSignal(preferences.autosave_minutes_changed) as changed:
        preferences.set_autosave_minutes(1)
    assert changed.args == [1]
    with qtbot.assertNotEmitted(preferences.autosave_minutes_changed):
        preferences.set_autosave_minutes(1)
    for invalid in (0, 61, True, "15", None):
        preferences.set_autosave_minutes(60)
        assert preferences.autosave_minutes == 60
        preferences.set_autosave_minutes(invalid)
        assert preferences.autosave_minutes == DEFAULT_AUTOSAVE_MINUTES


def test_autosave_seconds_validate_values_and_notify_subminute_changes(qtbot):
    from simulab_desktop.ui.editor_preferences import DEFAULT_AUTOSAVE_SECONDS, EditorPreferences

    preferences = EditorPreferences()
    preferences.set_autosave_seconds(10)
    with qtbot.waitSignal(preferences.autosave_seconds_changed) as changed:
        preferences.set_autosave_seconds(30)
    assert changed.args == [30]
    with qtbot.assertNotEmitted(preferences.autosave_seconds_changed):
        preferences.set_autosave_seconds(30)
    for invalid in (0, 1, 9, 11, 3601, 10.0, True, "30", None):
        preferences.set_autosave_seconds(10)
        preferences.set_autosave_seconds(invalid)
        assert preferences.autosave_seconds == DEFAULT_AUTOSAVE_SECONDS


def test_center_guide_profile_round_trips_and_recovers_invalid_fields():
    import json

    from simulab_desktop.ui.center_guides import CENTER_GUIDE_SETTING, CenterGuideSettings

    default = CenterGuideSettings()
    assert not default.visible
    assert CenterGuideSettings.from_profile({}) == default
    assert CenterGuideSettings.from_profile({CENTER_GUIDE_SETTING: "invalid"}) == default
    legacy = CenterGuideSettings.from_profile({CENTER_GUIDE_SETTING: {
        "style": "dotted", "width": 3.5, "color": "#A4BC23",
    }})
    assert legacy == CenterGuideSettings("dotted", 3.5, "#a4bc23", visible=False)
    custom = CenterGuideSettings("dotted", 3.5, "#a4bc23", visible=True)
    persisted = json.loads(json.dumps({CENTER_GUIDE_SETTING: custom.to_profile()}))
    assert persisted[CENTER_GUIDE_SETTING]["visible"] is True
    assert CenterGuideSettings.from_profile(persisted) == custom

    for width in (0, 9, True, "3", float("nan"), float("inf")):
        settings = CenterGuideSettings.from_profile({CENTER_GUIDE_SETTING: {
            "style": "dashed", "width": width, "color": "#ff001122", "visible": "true",
        }})
        assert settings == CenterGuideSettings("dashed", default.width, default.color)
    assert CenterGuideSettings.from_profile({CENTER_GUIDE_SETTING: {"style": []}}) == default


def test_center_guide_pen_uses_screen_width_and_configured_color():
    from PySide6.QtGui import QColor

    from simulab_desktop.ui.center_guides import CenterGuideSettings

    theme_ink = QColor("#233544")
    default = CenterGuideSettings().pen(theme_ink)
    assert default.isCosmetic()
    assert default.style() == Qt.PenStyle.SolidLine
    assert default.widthF() == 2.0
    assert default.color().getRgb() == (35, 53, 68, 120)
    assert theme_ink.alpha() == 255

    custom = CenterGuideSettings("dashed", 5, "#b12ea2").pen(theme_ink)
    assert custom.isCosmetic()
    assert custom.style() == Qt.PenStyle.DashLine
    assert custom.widthF() == 5.0
    assert custom.color() == QColor("#b12ea2")


def test_center_guide_change_notifies_live_editors_independently_of_cursor_and_grid(qtbot):
    from simulab_desktop.ui.center_guides import CenterGuideSettings
    from simulab_desktop.ui.editor_preferences import EditorPreferences

    preferences = EditorPreferences()
    changed = CenterGuideSettings("dotted", 4, "#aa2233", visible=True)
    previous_grid = preferences.schematic_grid
    with qtbot.waitSignal(preferences.center_guides_changed) as event:
        preferences.set_center_guides(changed)
    assert event.args == [changed]
    assert preferences.center_guides == changed
    assert preferences.cursor_mode == "arrow"
    assert preferences.schematic_grid == previous_grid
    with qtbot.assertNotEmitted(preferences.center_guides_changed):
        preferences.set_center_guides(changed)
        preferences.set_cursor_mode("small")
    assert preferences.center_guides == changed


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
