"""@brief Verify rendered faces, scene hit testing and native 3D camera gestures."""

from dataclasses import dataclass

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDropEvent, QImage, QWheelEvent
import pytest

from simulab_desktop.ui.simulation3d_canvas import MODEL_MIME_TYPE, SceneCanvas, SceneVisual


@dataclass(frozen=True)
class _Face:
    vertices: tuple
    color: str


def _square(identifier, color, height, x=0.):
    vertices = ((x - .5, -.5, height), (x + .5, -.5, height),
                (x + .5, .5, height), (x - .5, .5, height))
    return SceneVisual(identifier, identifier, (_Face(vertices, color),))


@pytest.fixture
def canvas(qtbot):
    view = SceneCanvas()
    qtbot.addWidget(view)
    view.resize(720, 520)
    view.show()
    return view


def _render(view):
    image = QImage(view.size(), QImage.Format.Format_RGB32)
    view.render(image)
    return image


def test_floor_uses_opaque_neighboring_tiles_with_visible_seams(canvas):
    canvas.top_view()
    view = canvas._projection()
    image = _render(canvas)

    def lightness(x, y):
        return image.pixelColor(view.point(x, y, 0).toPoint()).lightness()

    first = lightness(.25, .25)
    neighbor = lightness(.75, .25)
    assert first != neighbor
    assert first == lightness(.75, .75)
    assert lightness(.5, .25) < min(first, neighbor)


def test_3d_scene_renders_and_picks_the_nearest_face(canvas, qtbot):
    # Feed the front face first so selecting it depends on depth rather than input order.
    canvas.set_scene((_square("upper", "#ee4930", 1), _square("lower", "#4575e7", 0)))
    canvas.top_view()
    canvas.fit_view()
    image = _render(canvas)
    center = canvas.rect().center()
    color = image.pixelColor(center)
    assert color.red() > color.blue() + 90
    with qtbot.waitSignal(canvas.selectionChanged, timeout=600) as selected:
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=center)
    assert selected.args == ["upper"]
    with qtbot.waitSignal(canvas.selectionChanged, timeout=600) as cleared:
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert cleared.args == [""]


def test_shift_drag_is_one_scene_space_move(canvas, qtbot):
    canvas.set_scene((_square("robot", "#ee4930", 1),))
    canvas.top_view()
    canvas.fit_view()
    _render(canvas)
    center = canvas.rect().center()
    projected_scale = canvas._projection().scale
    motions = []
    canvas.objectMoveRequested.connect(lambda *args: motions.append(args))
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, center)
    qtbot.mouseMove(canvas, center + QPoint(45, 20))
    assert not motions
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                       center + QPoint(90, 40))
    assert len(motions) == 1
    identifier, x, y = motions[0]
    assert identifier == "robot"
    assert (x, y) == pytest.approx((90 / projected_scale, 40 / projected_scale))


def test_camera_gestures_and_view_presets_survive_scene_refresh(canvas, qtbot):
    canvas.set_scene((_square("robot", "#ee4930", 1),))
    canvas.fit_view()
    center = canvas.rect().center()
    initial = canvas._projection()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=center + QPoint(42, 30))
    orbit = canvas._projection()
    assert orbit.c != pytest.approx(initial.c)
    assert orbit.rise != pytest.approx(initial.rise)
    qtbot.mousePress(canvas, Qt.MouseButton.RightButton, pos=center)
    qtbot.mouseRelease(canvas, Qt.MouseButton.RightButton, pos=center + QPoint(39, 24))
    panned = canvas._projection()
    assert panned.center - orbit.center == QPointF(39, 24)
    wheel = QWheelEvent(QPointF(center), QPointF(canvas.mapToGlobal(center)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    canvas.wheelEvent(wheel)
    zoomed = canvas._projection()
    assert zoomed.scale > panned.scale
    canvas.set_scene((_square("robot", "#ee4930", 1, x=10),))
    assert canvas._projection() == zoomed
    canvas.front_view()
    assert canvas._projection().rise == pytest.approx(0.)
    canvas.top_view()
    assert canvas._projection().rise == pytest.approx(1.)
    canvas.isometric_view()
    assert 0. < canvas._projection().rise < 1.
    canvas.fit_view()
    assert canvas._projection().target == pytest.approx((10., 0., 1.))


def test_demo_camera_keeps_a_driven_robot_in_view_without_zooming(canvas):
    canvas.set_scene((_square("robot", "#ee4930", 1),))
    canvas.fit_view(minimum_extent=(2., 1.5))
    initial = canvas._projection()
    distant = (3., -1., 0.)
    assert not canvas.rect().contains(initial.point(*distant).toPoint())

    canvas.keep_visible(distant)
    moved = canvas._projection()
    assert canvas.rect().contains(moved.point(*distant).toPoint())
    assert (moved.scale, moved.c, moved.rise) == (initial.scale, initial.c, initial.rise)
    canvas.keep_visible(distant)
    assert canvas._projection().center == moved.center


def test_palette_drop_projects_pointer_to_scene_floor(canvas, qtbot):
    canvas.set_scene((_square("robot", "#ee4930", 1, x=3),))
    canvas.fit_view()
    point = canvas._projection().point(3.8, -.4, 0)
    mime = QMimeData()
    mime.setData(MODEL_MIME_TYPE, b"arm-6dof")
    drop = QDropEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)
    with qtbot.waitSignal(canvas.modelDropped, timeout=600) as dropped:
        canvas.dropEvent(drop)
    assert drop.isAccepted()
    assert dropped.args[0] == "arm-6dof"
    assert dropped.args[1:] == pytest.approx([3.8, -.4])
    mime.setData(MODEL_MIME_TYPE, b"../external")
    invalid_drop = QDropEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
    canvas.dropEvent(invalid_drop)
    assert not invalid_drop.isAccepted()
