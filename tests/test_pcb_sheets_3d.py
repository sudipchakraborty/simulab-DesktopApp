"""Regression coverage for independent PCB sheets and native board geometry in 3D."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QListWidget

from simulab_desktop.pcb.native_board import NativeBoardService
from simulab_desktop.pcb.native_document import Node, atom, load_board
from simulab_desktop.pcb.scene_3d import board_3d_scene
from simulab_desktop.pcb.sheets import add_pcb_sheet, create_empty_pcb, load_pcb_sheets
from simulab_desktop.pcb.title_block import PcbTitleBlock, read_pcb_title, title_block_request
from simulab_desktop.ui.pcb_3d import Board3DView, show_pcb_3d
from simulab_desktop.ui.pcb_print import BoardPrintOptions, export_board_pdf
from simulab_desktop.ui.pcb_sheets import PcbSheetPanel


def test_pcb_sheets_round_trip_independently_and_reject_stale_appends(tmp_path):
    first_title = PcbTitleBlock(title='Power "A"', revision="A", drawn_by="S. Engineer")
    path = create_empty_pcb(tmp_path / "power.kicad_pcb", first_title, width=95, height=42)
    original = path.read_bytes()
    collection = load_pcb_sheets(path)
    assert collection.sheets[0].name == first_title.title
    second = PcbTitleBlock(title="Connector PCB", company="Example", notes="J2 pin map")
    expanded = add_pcb_sheet(collection, second, width=25, height=30)
    child = expanded.sheets[-1]
    assert load_pcb_sheets(child.path) == expanded
    assert read_pcb_title(path) == first_title
    assert read_pcb_title(child.path) == second
    assert NativeBoardService().board_info(child.path)["width"] == 25
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="changed on disk"):
        add_pcb_sheet(collection, PcbTitleBlock(title="Stale edit"), width=20, height=20)
    assert len(list(tmp_path.glob("*.kicad_pcb"))) == 2

    service = NativeBoardService()
    edited = replace(second, revision="B")
    assert service.apply_canvas_edit(child.path, title_block_request(edited))["changed"]
    assert read_pcb_title(child.path) == edited
    assert not service.apply_canvas_edit(child.path, title_block_request(edited))["changed"]
    with pytest.raises(ValueError, match="already exists"):
        create_empty_pcb(path, first_title)


def test_3d_scene_uses_substrate_thickness_actual_drill_and_front_and_back_copper(tmp_path):
    board = create_empty_pcb(tmp_path / "board.kicad_pcb", PcbTitleBlock(title="Board"), width=10, height=15)
    document = load_board(board)
    document.get("general").set("thickness", atom(2.4))
    document.items.append(Node("via", [Node("at", [atom(43), atom(45)]), Node("size", [atom(1)]),
                                      Node("drill", [atom(.5)]), Node("layers", ["F.Cu", "B.Cu"])]))
    scene = board_3d_scene(document)
    assert scene.thickness == 2.4
    assert scene.bounds == (40., 40., 50., 55.)
    assert len(scene.substrate) == 1 and len(scene.substrate[0].holes) == 1
    assert len(scene.front.pads) == len(scene.back.pads) == 1
    assert len(scene.front.pads[0].holes) == len(scene.back.pads[0].holes) == 1


def test_sheet_browser_activates_independent_page_and_native_3d_responds_to_drag(qtbot, tmp_path):
    root = create_empty_pcb(tmp_path / "board.kicad_pcb", PcbTitleBlock(title="Front panel"))
    collection = add_pcb_sheet(load_pcb_sheets(root), PcbTitleBlock(title="Rear module"))
    panel = PcbSheetPanel()
    qtbot.addWidget(panel)
    panel.set_sheets(collection, root)
    panel.show()
    rows = panel.findChild(QListWidget)
    target = rows.visualItemRect(rows.item(1)).center()
    QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=target)
    with qtbot.waitSignal(panel.sheet_activated, timeout=1000) as opened:
        QTest.mouseDClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=target)
    assert opened.args == [str(collection.sheets[1].path)]

    dialog = show_pcb_3d(collection.sheets[1].path)
    qtbot.addWidget(dialog)
    canvas = dialog.findChild(Board3DView)
    original = canvas.grab().toImage()
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(300, 220))
    QTest.mouseMove(canvas, QPoint(475, 295))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QPoint(475, 295))
    assert canvas.grab().toImage() != original
    canvas.reset_view()
    assert canvas.grab().toImage() == original


def test_print_title_block_reserves_space_in_both_actual_size_and_fit(qapp, tmp_path):
    tall_plot = b'<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="172mm" viewBox="0 0 40 172"/>'
    output = tmp_path / "drawing.pdf"
    assert export_board_pdf(tall_plot, output).is_file()
    before = output.read_bytes()
    options = BoardPrintOptions(title_block=PcbTitleBlock(title="Board drawing", date="2026-12-08", revision="A"))
    with pytest.raises(ValueError, match="Fit to page"):
        export_board_pdf(tall_plot, output, options)
    assert output.read_bytes() == before
    assert export_board_pdf(tall_plot, output, replace(options, actual_size=False)).read_bytes() != before
