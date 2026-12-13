"""Exercise persistent artwork edits and viewport marquee gestures."""

from hashlib import sha256

import pytest


BOARD = '''(kicad_pcb (version 20260206)
    (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (17 "Dwgs.User" user) (25 "Edge.Cuts" user))
    (gr_rect (start 0 0) (end 45 45) (stroke (width .05) (type default)) (fill no) (layer "Edge.Cuts"))
    (gr_rect (start 8 9) (end 12 13) (stroke (width .15) (type default)) (fill no) (layer "Dwgs.User") (uuid "rect"))
    (gr_circle (center 18 11) (end 20 11) (stroke (width .15) (type default)) (fill no) (layer "Dwgs.User") (uuid "circle"))
    (gr_text "Board label" (at 15 17) (layer "Dwgs.User") (uuid "text") (effects (font (size 1 1) (thickness .15))))
    (footprint "Example" (at 30 30 90) (layer "F.Cu") (uuid "part")
      (property "Reference" "R1" (at 0 3 90) (layer "F.SilkS") (effects (font (size 1 1) (thickness .15))))
      (pad "1" smd rect (at 0 0 90) (size 1 2) (layers "F.Cu") (uuid "pad"))))'''


def test_legend_moves_in_board_coordinates_for_rotated_footprint(tmp_path):
    from simulab_desktop.pcb.native_board import NativeBoardService

    path = tmp_path / "edit.kicad_pcb"
    path.write_text(BOARD, encoding="utf-8")
    service = NativeBoardService()
    _, before, *_ = service.preview_snapshot(path)
    legend = next(row for row in before["texts"] if row["footprint_uuid"])
    key = legend["selection_key"]
    revision = sha256(path.read_bytes()).hexdigest()
    result = service.apply_canvas_edit(path, {"operation": "edit-objects", "action": "move", "ids": (key,),
                                             "dx": -3, "dy": 5}, expected_revision=revision)
    assert result["changed"]
    info, after, *_ = service.preview_snapshot(path)
    moved = next(row for row in after["texts"] if row["selection_key"] == key)
    assert (moved["x"], moved["y"], moved["angle"]) == pytest.approx((legend["x"] - 3, legend["y"] + 5, 90))
    assert info["footprint_locations"][0]["x"] == 30
    assert after["pads"] == before["pads"]


def test_resize_and_group_paste_have_independent_uuids(tmp_path):
    from simulab_desktop.pcb.native_board import NativeBoardService

    path = tmp_path / "edit.kicad_pcb"
    path.write_text(BOARD, encoding="utf-8")
    service = NativeBoardService()

    def edit(action, **request):
        return service.apply_canvas_edit(path, {"operation": "edit-objects", "action": action, **request})

    edit("resize", ids=("rect",), points=((7, 8), (13, 14)))
    edit("resize", ids=("circle",), points=((18, 11), (21, 11)))
    edit("resize", ids=("text",), scale=2.)
    edit("rotate", ids=("rect", "circle", "text"), pivot=(15., 15.), angle=-90.)
    selection = service.read_canvas_objects(path, ("rect", "circle", "text"))
    pasted = edit("paste", items=selection, dx=16., dy=2.)
    assert len(set(pasted["selected_ids"])) == 3
    _, design, *_ = service.preview_snapshot(path)
    assert len(design["graphics"]) == 5
    labels = [row for row in design["texts"] if not row["footprint_uuid"]]
    assert all((row["size"] == (2., 2.) and row["angle"] == -90) for row in labels)
    assert (labels[1]["x"] - labels[0]["x"], labels[1]["y"] - labels[0]["y"]) == (16., 2.)


def test_locked_artwork_prevents_the_entire_group_edit(tmp_path):
    from simulab_desktop.pcb.native_board import NativeBoardService

    path = tmp_path / "locked.kicad_pcb"
    path.write_text(BOARD.replace('(uuid "rect")', '(uuid "rect") (locked yes)'), encoding="utf-8")
    original = path.read_bytes()
    service = NativeBoardService()
    with pytest.raises(ValueError, match="Unlock the selected"):
        service.apply_canvas_edit(path, {"operation": "edit-objects", "action": "move", "ids": ("rect", "circle"),
                                         "dx": 2., "dy": 3.})
    assert path.read_bytes() == original


@pytest.mark.parametrize("numeric", [False, True])
def test_connected_selection_moves_and_pastes_without_joining_original_net(tmp_path, numeric):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.native_connectivity import net_connections
    from simulab_desktop.pcb.native_document import inspect_board, load_board

    path = tmp_path / "connected.kicad_pcb"
    pad_net, trace_net = ('1 "power"', '1') if numeric else ('"power"', '"power"')
    net_table = '(net 1 "power")' if numeric else ''
    path.write_text(BOARD[:-1] + f'''
        {net_table}
        (footprint "A" (at 8 25) (layer "F.Cu") (uuid "a")
          (property "Reference" "A1")
          (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net {pad_net}) (uuid "a-pad")))
        (footprint "B" (at 19 25) (layer "F.Cu") (uuid "b")
          (property "Reference" "B1")
          (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net {pad_net}) (uuid "b-pad")))
        (segment (start 8 25) (end 12 25) (width .2) (layer "F.Cu") (net {trace_net}) (uuid "route1"))
        (segment (start 12 25) (end 19 25) (width .2) (layer "F.Cu") (net {trace_net}) (uuid "route2")))''', encoding="utf-8")
    service = NativeBoardService()
    original = path.read_bytes()

    def edit(action, **request):
        return service.apply_canvas_edit(path, {"operation": "edit-objects", "action": action, **request})

    ids = ("a", "b", "route1", "route2")
    with pytest.raises(ValueError, match="preserve their routes"):
        edit("move", ids=("route1",), dx=0., dy=2.)
    assert path.read_bytes() == original
    edit("move", ids=ids, dx=0., dy=3.)
    copied = service.read_canvas_objects(path, ids)
    pasted = edit("paste", items=copied, dx=0., dy=7.)
    assert len(pasted["selected_ids"]) == 4
    snapshot = inspect_board(load_board(path))
    assert not net_connections(snapshot)
    assert {row["net"] for row in snapshot["design"]["tracks"]} == {"power", "power_COPY"}
    assert {part["reference"] for part in snapshot["info"]["footprint_locations"]} >= {"A1", "A1_COPY1", "B1", "B1_COPY1"}


def test_marquee_group_drag_and_right_click_clear(qtbot):
    from PySide6.QtCore import Qt

    from simulab_desktop.pcb.native_document import inspect_board, parse
    from simulab_desktop.pcb.native_preview import render_document
    from simulab_desktop.ui.pcb_object_selection import PcbObjectSelection
    from simulab_desktop.ui.pcb_widgets import BoardPreview

    board = parse(BOARD)
    inspection = inspect_board(board)
    layers = ("Dwgs.User", "F.SilkS", "F.Cu", "Edge.Cuts")
    canvas = BoardPreview()
    qtbot.addWidget(canvas)
    canvas.resize(800, 670)
    canvas.set_plot(render_document(board, inspection, layers), plot_origin=(0., 0.))
    canvas.show()
    qtbot.wait(20)
    edits = []
    selection = PcbObjectSelection(canvas, lambda label, request: edits.append(request))
    selection.set_design(inspection["info"], inspection["design"], layers)
    selection.set_ready(True)

    def drag(start, end):
        qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(*start))
        qtbot.mouseMove(canvas.viewport(), pos=canvas._viewport_point(*end))
        qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(*end))

    drag((6, 6), (22, 14.5))
    assert set(selection.selected_ids) == {"rect", "circle"}
    drag((10, 9), (12, 12))
    assert edits[0]["action"] == "move"
    assert set(edits[0]["ids"]) == {"rect", "circle"}
    assert (edits[0]["dx"], edits[0]["dy"]) == pytest.approx((2, 3), abs=.15)
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.RightButton, pos=canvas._viewport_point(10, 9))
    assert set(selection.selected_ids) == {"rect", "circle"}
    qtbot.mouseMove(canvas.viewport(), pos=canvas._viewport_point(13, 11))
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.RightButton, pos=canvas._viewport_point(13, 11))
    assert set(selection.selected_ids) == {"rect", "circle"}
    qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.RightButton, pos=canvas._viewport_point(10, 9))
    assert not selection.selected_ids
    qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(10, 9))
    assert selection.selected_ids == ("rect",)
    drag((12, 13), (14, 15))
    assert edits[-1]["action"] == "resize"
    for actual, expected in zip(edits[-1]["points"], ((8, 9), (14, 15))):
        assert actual == pytest.approx(expected, abs=.15)
    legend = next(row for row in inspection["design"]["texts"] if row["footprint_uuid"])
    drag((legend["x"], legend["y"]), (legend["x"] + 2, legend["y"] + 1))
    assert edits[-1]["action"] == "move"
    assert edits[-1]["ids"] == (legend["selection_key"],)


@pytest.mark.parametrize("edge,axis,side", [
    (4, 0, -1), (5, 0, 1), (6, 1, -1), (7, 1, 1),
], ids=["left", "right", "top", "bottom"])
def test_image_edge_handle_stretches_one_axis_and_undo_restores_original(qtbot, tmp_path, edge, axis, side):
    from base64 import b64decode
    from xml.etree import ElementTree

    from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QMouseEvent, QTransform
    from PySide6.QtWidgets import QApplication

    from simulab_desktop.pcb.edit_history import record_board_edit
    from simulab_desktop.pcb.native_artwork import draw_board_artwork
    from simulab_desktop.pcb.native_board import NativeBoardService, NativeDragSnapshot
    from simulab_desktop.pcb.native_document import atom, inspect_board, load_board, parse
    from simulab_desktop.pcb.native_preview import render_document
    from simulab_desktop.ui.pcb_object_selection import PcbObjectSelection
    from simulab_desktop.ui.pcb_widgets import BoardPreview

    image = QImage(36, 24, QImage.Format.Format_ARGB32)
    ink = QColor(0, 255, 255, 140)
    image.fill(ink)
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    buffer.close()

    board = parse(BOARD)
    draw_board_artwork(board, {"kind": "image", "layer": "Dwgs.User", "points": ((32., 15.),),
                               "image_width": 12., "png": bytes(buffer.data())})
    image_node, = board.all("image")
    image_node.set("rotate", atom(35.))
    image_node.set("opacity", atom(.65))
    path = tmp_path / "image-stretch.kicad_pcb"
    original = board.dump().encode("utf-8")
    path.write_bytes(original)
    inspection = inspect_board(board)
    before, = inspection["design"]["images"]
    selected_id = before["uuid"]
    layers = ("Dwgs.User", "Edge.Cuts")

    canvas = BoardPreview()
    qtbot.addWidget(canvas)
    canvas.resize(800, 670)
    canvas.set_plot(render_document(board, inspection, layers), plot_origin=(0., 0.))
    canvas.show()
    qtbot.wait(20)
    service = NativeBoardService()
    history = []
    edits = []

    def commit(label, request):
        edits.append(request)
        revision = sha256(path.read_bytes()).hexdigest()
        result, change = record_board_edit(path, revision, label, lambda: service.apply_canvas_edit(
            path, request, expected_revision=revision,
        ))
        assert result["changed"] and change is not None
        history.append(change)

    selection = PcbObjectSelection(canvas, commit)
    selection.set_design(inspection["info"], inspection["design"], layers)
    selection.set_ready(True)
    qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(*before["center"]))
    assert selection.selected_ids == (selected_id,)
    assert len(selection._handles) == 8

    def image_to_board(row):
        transform = QTransform()
        transform.translate(*row["center"])
        transform.rotate(-row["angle"])
        return transform

    before_transform = image_to_board(before)
    dims = (before["width"], before["height"])
    half_w, half_h = (value / 2 for value in dims)
    local_midpoints = (-half_w, 0.), (half_w, 0.), (0., -half_h), (0., half_h)
    for marker, point in zip(selection._handles[4:], local_midpoints, strict=True):
        expected = before_transform.map(QPointF(*point))
        assert canvas.mapFromScene(marker.pos()) == canvas._viewport_point(expected.x(), expected.y())

    local_start = local_midpoints[edge - 4]
    local_end = list(local_start)
    local_end[axis] += side * 4.
    local_end[1 - axis] += 2.  # An off-axis drag must leave the perpendicular dimension alone.
    start = canvas._viewport_point(*before_transform.map(QPointF(*local_start)).toTuple())
    end = canvas._viewport_point(*before_transform.map(QPointF(*local_end)).toTuple())
    drafts = []
    canvas.drag_preview_requested.connect(drafts.append)
    viewport = canvas.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    motion = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                         Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, motion)

    draft, = drafts
    preview = NativeDragSnapshot(path, sha256(original).hexdigest()).render(draft, layers)
    graphic = ElementTree.fromstring(preview).find("{*}g/{*}image")
    assert graphic is not None and graphic.get("preserveAspectRatio") == "none"
    preview_size = tuple(float(graphic.get(dimension)) for dimension in ("width", "height"))
    assert preview_size == pytest.approx(draft["image_size"], abs=.0001)
    assert "png" not in draft
    assert not edits and path.read_bytes() == original
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)

    edit, = edits
    assert edit["action"] == "resize" and edit["ids"] == (selected_id,)
    assert edit["image_axis"] == "xy"[axis]
    assert edit["image_size"][axis] == pytest.approx(dims[axis] + 4., abs=.15)
    assert edit["image_size"][1 - axis] == pytest.approx(dims[1 - axis])

    stored, = inspect_board(load_board(path))["design"]["images"]
    assert (stored["uuid"], stored["layer"], stored["angle"], stored["opacity"]) == (
        selected_id, before["layer"], before["angle"], before["opacity"],
    )
    resized_dims = (stored["width"], stored["height"])
    assert resized_dims[axis] == pytest.approx(edit["image_size"][axis], abs=.03)
    assert resized_dims[1 - axis] == pytest.approx(dims[1 - axis], abs=.0001)
    opposite = [0., 0.]
    opposite[axis] = -side * dims[axis] / 2
    fixed_point = before_transform.map(QPointF(*opposite))
    opposite[axis] = -side * resized_dims[axis] / 2
    assert image_to_board(stored).map(QPointF(*opposite)).toTuple() == pytest.approx(fixed_point.toTuple(), abs=.03)
    png = QImage.fromData(b64decode(stored["payload"]), "PNG")
    assert png.pixelColor(png.width() // 2, png.height() // 2) == ink

    change, = history
    changed_bytes = path.read_bytes()
    change.restore(path, undo=True)
    assert path.read_bytes() == original
    change.restore(path, undo=False)
    assert path.read_bytes() == changed_bytes

    geometry = selection._objects[selected_id]
    corner = geometry.handles[0]
    center = QPointF(*before["center"])
    fields, _ = geometry.resize(0, center + (corner - center) * 1.5)
    assert fields == {"scale": pytest.approx(1.5)}
