"""Verify persistent graphical PCB items in the native board plot."""

from xml.etree import ElementTree

import pytest


_BOARD = '''(kicad_pcb
  (version 20260206)
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (17 "Dwgs.User" user) (25 "Edge.Cuts" user))
  (gr_rect (start 10 10) (end 40 40) (stroke (width .05) (type default)) (fill no) (layer "Edge.Cuts")))'''


@pytest.mark.parametrize("kind,points,tag,additional", [
    ("line", ((15, 17), (20, 18)), "gr_line", {}),
    ("polyline", ((15, 17), (20, 18), (24, 18)), "gr_line", {}),
    ("rectangle", ((15, 17), (20, 18)), "gr_rect", {}),
    ("circle", ((15, 17), (20, 18)), "gr_circle", {}),
    ("arc", ((15, 17), (20, 18), (21, 20)), "gr_arc", {}),
    ("polygon", ((15, 17), (20, 18), (21, 20)), "gr_poly", {}),
    ("text", ((15, 17),), "gr_text", {"text": "PCB & silk"}),
    ("dimension", ((15, 17), (20, 17)), "gr_text", {}),
])
def test_native_board_graphics_save_and_render(kind, points, tag, additional):
    from simulab_desktop.pcb.native_artwork import draw_board_artwork
    from simulab_desktop.pcb.native_document import inspect_board, parse
    from simulab_desktop.pcb.native_preview import render_document

    document = parse(_BOARD)
    result = draw_board_artwork(document, {"kind": kind, "layer": "Dwgs.User", "points": points, **additional})
    assert result["changed"]
    saved = parse(document.dump())
    required = [node for node in saved.all(tag) if node.get("layer").value() == "Dwgs.User"]
    assert required and all(node.identity for node in required)
    model = inspect_board(saved)
    image = ElementTree.fromstring(render_document(saved, model, ("Dwgs.User", "Edge.Cuts")))
    layer = next(item for item in image.iter() if item.get("data-layer") == "Dwgs.User")
    assert len(layer)
    if tag == "gr_text":
        assert next(item for item in layer if item.tag.endswith("text")).text == ("PCB & silk" if kind == "text" else "5 mm")


def test_native_artwork_refuses_a_flat_arc_or_copper_annotation():
    from simulab_desktop.pcb.native_artwork import draw_board_artwork
    from simulab_desktop.pcb.native_document import parse

    document = parse(_BOARD)
    with pytest.raises(ValueError, match="arc"):
        draw_board_artwork(document, {"kind": "arc", "layer": "Dwgs.User", "points": ((1, 1), (2, 2), (3, 3))})
    with pytest.raises(ValueError, match="layer"):
        draw_board_artwork(document, {"kind": "line", "layer": "F.Cu", "points": ((1, 1), (2, 2))})
    assert document.dump() == _BOARD


@pytest.mark.parametrize("extension", ("png", "jpg"))
def test_reference_image_tool_embeds_and_renders_selected_file(qtbot, tmp_path, monkeypatch, extension):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    from simulab_desktop.pcb.native_artwork import draw_board_artwork
    from simulab_desktop.pcb.native_document import inspect_board, parse
    from simulab_desktop.pcb.native_preview import render_document
    from simulab_desktop.ui.pcb_drawing_tools import PcbDrawingTools
    from simulab_desktop.ui.pcb_widgets import BoardPreview

    source = QImage(10, 5, QImage.Format.Format_ARGB32)
    source.fill(QColor("#2397e3"))
    filename = tmp_path / f"reference.{extension}"
    assert source.save(str(filename))
    color = QImage(str(filename)).pixelColor(5, 2)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(filename), ""))
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *args: (10., True))
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, message: pytest.fail(f"{title}: {message}"))

    document = parse(_BOARD)
    canvas = BoardPreview()
    qtbot.addWidget(canvas)
    canvas.resize(720, 620)
    canvas.set_plot(render_document(document, None, ("Dwgs.User", "Edge.Cuts")), plot_origin=(10., 10.))
    canvas.show()
    tools = PcbDrawingTools(canvas, lambda _, request: draw_board_artwork(document, request))
    qtbot.addWidget(tools)
    tools.set_ready(True)
    tools.layer.setCurrentText("Dwgs.User")
    tools.buttons["image"].click()
    assert canvas.property("pcbDrawingMode")
    qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(25, 25))
    assert not canvas.property("pcbDrawingMode")

    saved = parse(document.dump())
    model = inspect_board(saved)
    image, = model["design"]["images"]
    assert image["center"] == pytest.approx((25., 25.), abs=.1)
    assert image["width"] == pytest.approx(10.) and image["height"] == pytest.approx(5.)
    svg = render_document(saved, model, ("Dwgs.User",))
    assert b'data:image/png;base64,' in svg
    assert b'data:image/png;base64,' not in render_document(saved, model, ("F.Cu",))
    renderer = QSvgRenderer(svg)
    assert renderer.isValid()
    display = QImage(315, 315, QImage.Format.Format_ARGB32)
    display.fill(QColor("#222222"))
    painter = QPainter(display)
    renderer.render(painter)
    painter.end()
    assert display.pixelColor(157, 157) == color


def test_sidebar_drawing_gestures_make_one_commit_per_tool(qtbot):
    from PySide6.QtCore import Qt
    from simulab_desktop.pcb.native_document import parse
    from simulab_desktop.pcb.native_preview import render_document
    from simulab_desktop.ui.pcb_drawing_tools import PcbDrawingTools
    from simulab_desktop.ui.pcb_widgets import BoardPreview

    canvas = BoardPreview()
    qtbot.addWidget(canvas)
    canvas.resize(720, 620)
    canvas.set_plot(render_document(parse(_BOARD), None, ("Dwgs.User", "Edge.Cuts")), plot_origin=(10., 10.))
    canvas.show()
    commits = []
    tools = PcbDrawingTools(canvas, lambda label, request: commits.append((label, request)),
                             zone_options=lambda: {"layer": "B.Cu", "net": "GND", "clearance": .3})
    qtbot.addWidget(tools)
    tools.set_ready(True)
    tools.show()

    tools.buttons["rectangle"].click()
    assert canvas.property("pcbDrawingMode")
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(14, 15))
    qtbot.mouseMove(canvas.viewport(), pos=canvas._viewport_point(18, 22))
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(18, 22))
    assert not canvas.property("pcbDrawingMode")
    assert len(commits) == 1 and commits[0][1]["kind"] == "rectangle"
    for got, expected in zip(commits[0][1]["points"], ((14, 15), (18, 22))):
        assert got == pytest.approx(expected, abs=.1)

    tools.buttons["pour"].click()
    for position in ((20, 22), (25, 25), (23, 27)):
        qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(*position))
    qtbot.keyClick(canvas, Qt.Key.Key_Return)
    assert len(commits) == 2
    assert commits[1][1]["operation"] == "copper-pour" and commits[1][1]["net"] == "GND"
    assert len(commits[1][1]["points"]) == 3

    tools.buttons["polyline"].click()
    qtbot.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas._viewport_point(20, 20))
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    assert len(commits) == 2 and not canvas.property("pcbDrawingMode")


def test_native_artwork_saves_and_undoes_in_a_single_canvas_edit(tmp_path):
    from hashlib import sha256

    from simulab_desktop.pcb.edit_history import record_board_edit
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.native_document import parse

    original = _BOARD.encode()
    path = tmp_path / "marking.kicad_pcb"
    path.write_bytes(original)
    revision = sha256(original).hexdigest()
    request = {"operation": "draw-artwork", "kind": "polyline", "layer": "Dwgs.User",
               "points": ((16, 18), (17, 19), (22, 18))}
    result, history = record_board_edit(path, revision, "Polyline", lambda: NativeBoardService().apply_canvas_edit(
        path, request, expected_revision=revision,
    ))
    assert result["items_added"] == 2
    assert result["revision"] == sha256(path.read_bytes()).hexdigest()
    assert len(parse(path.read_text(encoding="utf-8")).all("gr_line")) == 2
    history.restore(path, undo=True)
    assert path.read_bytes() == original
