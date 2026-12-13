"""Verify native PCB commands, scratch boards, sheets, themes, and window lifetime."""

from collections import Counter

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QFileDialog, QMenuBar, QMessageBox, QPushButton, QToolTip, QWidget
import pytest

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.commands import parse_pcb_command
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.title_block import PcbTitleBlock, read_pcb_title
from simulab_desktop.ui import pcb_workspace
from simulab_desktop.ui.theme import apply_theme


def _workspace(qtbot, directory, *, parent=None):
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    window = pcb_workspace.PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=directory,
                                         footprint_directory=directory, parent=parent)
    if parent is None:
        qtbot.addWidget(window)
    window.resize(1160, 740)
    window.show()
    return window


def _ready(window):
    return window._task is None and not window._board_edit_active and window._shown_revision is not None


def test_double_escape_preserves_workspace_and_file_exit_closes(qtbot, tmp_path):
    window = _workspace(qtbot, tmp_path)
    qtbot.keyClick(window, Qt.Key.Key_Escape)
    qtbot.keyClick(window, Qt.Key.Key_Escape)
    assert window.isVisible()
    assert window.findChild(QAction, "pcbClose") is None
    file_menu = window.findChild(QMenuBar, "pcbMenuBar").actions()[0].menu()
    assert file_menu.actions()[-1].objectName() == "pcbExit"
    file_menu.actions()[-1].trigger()
    assert not window.isVisible()


def test_pcb_title_bar_close_uses_the_existing_guard_and_leaves_owner_open(qtbot, tmp_path, monkeypatch):
    owner = QWidget()
    owner.show()
    window = _workspace(qtbot, tmp_path, parent=owner)
    qtbot.addWidget(owner)
    assert window.windowFlags() & Qt.WindowType.WindowCloseButtonHint
    assert window.isWindow() and window.windowModality() == Qt.WindowModality.NonModal

    window.name.setText("Unsaved board name")
    decisions = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Discard))
    prompts = []

    def answer(_parent, title, *_args):
        prompts.append(title)
        return next(decisions)

    monkeypatch.setattr(QMessageBox, "question", answer)
    assert not window.close()
    assert window.isVisible()
    assert window.close()
    assert not window.isVisible()
    assert owner.isVisible()
    assert prompts == ["Unsaved PCB Project"] * 2


def test_light_theme_restores_from_pcb_settings(qtbot, tmp_path):
    window = _workspace(qtbot, tmp_path)
    next(action for action in window._theme_actions.actions() if action.data() == "light").trigger()
    canvas_color = window.preview.backgroundBrush().color()
    reopened = _workspace(qtbot, tmp_path)
    assert reopened._theme_actions.checkedAction().data() == "light"
    assert reopened.preview.backgroundBrush().color() == canvas_color
    assert canvas_color.lightness() > 200
    assert reopened.status.palette().color(QPalette.ColorRole.WindowText).lightness() < 90
    assert reopened.command_input.palette().color(QPalette.ColorRole.Base).lightness() > 200
    next(action for action in reopened._theme_actions.actions() if action.data() == "contrast").trigger()
    assert reopened.preview.backgroundBrush().color().name() == "#090909"
    assert reopened.status.palette().color(QPalette.ColorRole.WindowText).lightness() > 230


def test_dark_theme_with_white_canvas_updates_and_restores_pcb(qtbot, tmp_path):
    window = _workspace(qtbot, tmp_path)
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           b'<rect x="20" y="20" width="40" height="40" fill="#f2e991"/></svg>')
    window.preview.set_plot(svg)
    action = next((action for action in window._theme_actions.actions()
                   if action.data() == "dark-white-canvas"), None)
    assert action is not None and action.text() == "Dark with White Canvas"
    action.trigger()
    assert action.isChecked()
    assert window.preview.backgroundBrush().color().name() == "#ffffff"
    assert window.preview._plot_surface.brush().color().name() == "#ffffff"
    assert b'fill="#706016"' in bytes(window.preview._themed_svg(svg))

    window.close()
    reopened = _workspace(qtbot, tmp_path)
    assert reopened._theme_actions.checkedAction().data() == "dark-white-canvas"
    assert reopened.preview.backgroundBrush().color().name() == "#ffffff"
    assert reopened.status.palette().color(QPalette.ColorRole.WindowText).lightness() > 200
    assert reopened.command_input.palette().color(QPalette.ColorRole.Base).lightness() < 90


def _popup_text_contrast(pixmap):
    image = pixmap.toImage()
    colors = Counter(image.pixelColor(x, y).getRgbF()[:3]
                     for x in range(image.width()) for y in range(image.height()))

    def luminance(rgb):
        linear = (channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4 for channel in rgb)
        return sum(weight * channel for weight, channel in zip((.2126, .7152, .0722), linear))

    background = luminance(colors.most_common(1)[0][0])
    ink_values = (luminance(color) for color, count in colors.items() if count >= 3)
    return max((max(background, ink) + .05) / (min(background, ink) + .05)
               for ink in ink_values)


@pytest.mark.parametrize("theme", ("dark", "dark-white-canvas", "light", "contrast"))
def test_pcb_tooltip_and_highlighted_menu_text_have_contrast(qtbot, qapp, tmp_path, theme):
    previous_theme = qapp.property("simulabTheme") or "dark"
    apply_theme(qapp)
    window = _workspace(qtbot, tmp_path)
    qtbot.waitExposed(window)
    window._apply_view_theme(theme, save=False)
    window.preview_stack.setCurrentWidget(window.preview)
    bar = window.findChild(QMenuBar, "pcbMenuBar")
    board = next(action for action in bar.actions() if action.text() == "&Board")
    menu = board.menu()
    try:
        menu.popup(bar.mapToGlobal(bar.actionGeometry(board).bottomLeft()))
        selected = window.findChild(QAction, "pcbCreateFromScratch")
        menu.setActiveAction(selected)
        qapp.processEvents()
        menu_contrast = _popup_text_contrast(menu.grab(menu.actionGeometry(selected).adjusted(3, 2, -3, -2)))
        menu.close()

        viewport = window.preview.viewport()
        point = QPoint(20, 30)
        qtbot.mouseMove(viewport, pos=point)
        qapp.processEvents()
        QToolTip.showText(viewport.mapToGlobal(point), window.preview.toolTip(), viewport)
        qtbot.waitUntil(QToolTip.isVisible)
        tip = next(widget for widget in qapp.topLevelWidgets() if widget.inherits("QTipLabel") and widget.isVisible())
        tooltip_contrast = _popup_text_contrast(tip.grab(tip.rect().adjusted(3, 3, -3, -3)))
        assert min(menu_contrast, tooltip_contrast) >= 4.5, (menu_contrast, tooltip_contrast)
    finally:
        QToolTip.hideText()
        qtbot.waitUntil(lambda: not QToolTip.isVisible())
        menu.close()
        apply_theme(qapp, theme=previous_theme)


def test_scratch_board_supports_commands_footprints_and_independent_sheets(qtbot, tmp_path, monkeypatch):
    def no_kicad():
        pytest.fail("Native PCB editing launched KiCad")

    monkeypatch.setattr(KiCadToolchain, "discover", no_kicad)
    window = _workspace(qtbot, tmp_path)
    root = tmp_path / "Bench.kicad_pcb"
    manifest = tmp_path / "Bench.simulab-pcb.json"
    title = PcbTitleBlock(title="Bench", revision="A", company="Workshop", drawn_by="Engineer")
    sheet_title = PcbTitleBlock(title="Power", revision="B")
    titles = iter((title, sheet_title, PcbTitleBlock(title="Power", revision="C")))
    monkeypatch.setattr(pcb_workspace, "request_sheet_title", lambda *args, **kwargs: next(titles))
    monkeypatch.setattr(pcb_workspace, "rectangular_outline", lambda *args, **kwargs: {"width": 65., "height": 45.})
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(manifest), ""))
    window.findChild(QAction, "pcbCreateFromScratch").trigger()
    qtbot.waitUntil(lambda: _ready(window), timeout=6000)
    assert window.board_path == root and manifest.is_file()
    assert window._design["outline"]["width"] == 65.
    assert read_pcb_title(root) == title

    window.drawing_tools.layer.setCurrentText("Dwgs.User")
    window.command_input.setText('text 55 50 "Assembly side"')
    qtbot.keyClick(window.command_input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: _ready(window) and "Assembly side" in root.read_text(encoding="utf-8"), timeout=6000)
    assert window.command_input.text() == ""

    footprint = tmp_path / "connector.kicad_mod"
    footprint.write_text('(footprint "Test connector" (layer "F.Cu") '
                         '(pad "1" thru_hole circle (at 0 0) (size 2 2) (drill 1) (layers "*.Cu" "*.Mask")))',
                         encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(footprint), ""))
    monkeypatch.setattr(pcb_workspace, "standalone_footprint_properties", lambda *args, **kwargs: {
        "reference": "J1", "value": "Connector", "x": 60., "y": 60., "pad_nets": {"1": "VCC"},
    })
    window.findChild(QAction, "pcbPlaceFootprint").trigger()
    qtbot.waitUntil(lambda: _ready(window) and "Connector" in root.read_text(encoding="utf-8"), timeout=6000)
    assert any(pad["net"] == "VCC" for pad in window._design["pads"])

    window.sheet_panel.add_requested.emit()
    qtbot.waitUntil(lambda: _ready(window) and window.board_path != root, timeout=6000)
    sheet = window.board_path
    assert read_pcb_title(sheet) == sheet_title
    assert "Assembly side" not in sheet.read_text(encoding="utf-8")
    window.sheet_panel.template_requested.emit()
    qtbot.waitUntil(lambda: _ready(window) and read_pcb_title(sheet).revision == "C", timeout=6000)
    window.sheet_panel.sheet_activated.emit(str(root))
    qtbot.waitUntil(lambda: _ready(window) and window.board_path == root, timeout=6000)
    assert window._print_options().title_block == title
    window.findChild(QAction, "pcbView3d").trigger()
    assert window._view_3d is not None and window._view_3d.isVisible()
    window._view_3d.close()


def test_pcb_layer_tab_can_hide_and_restore_every_display_layer(qtbot, tmp_path, monkeypatch):
    from xml.etree import ElementTree

    board = tmp_path / "Bulk layers.kicad_pcb"
    board.write_text('''(kicad_pcb (version 20260206) (generator "test")
        (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (2 "B.Cu" signal)
                (25 "Edge.Cuts" user) (39 "User.1" user))
        (gr_rect (start 5 5) (end 65 55) (stroke (width 0.05) (type solid))
                 (fill none) (layer "Edge.Cuts"))
        (gr_line (start 10 10) (end 26 18) (stroke (width .15) (type solid))
                 (layer "User.1")))''', encoding="utf-8")
    original = board.read_bytes()

    window = _workspace(qtbot, tmp_path)
    errors = []
    monkeypatch.setattr(window, "_show_error", errors.append)
    assert window.open_board(board)
    qtbot.waitUntil(lambda: _ready(window), timeout=6000)
    tabs = window.inspector
    tabs.setCurrentIndex(next(index for index in range(tabs.count()) if tabs.tabText(index) == "Layers"))

    def plotted_layers():
        svg = window.preview._plot_svg
        return {element.attrib["data-layer"] for element in ElementTree.fromstring(svg).iter()
                if "data-layer" in element.attrib} if svg else set()

    def plot_ready():
        return window._task is None and not window._preview_timer.isActive()

    assert "Edge.Cuts" in plotted_layers()
    printed_layers = window._selected_layers(interactive=False)
    deselect_all = window.findChild(QPushButton, "pcbDeselectAllLayers")
    select_all = window.findChild(QPushButton, "pcbSelectAllLayers")
    assert deselect_all and deselect_all.isVisible()
    assert select_all and select_all.isVisible()
    qtbot.mouseClick(deselect_all, Qt.MouseButton.LeftButton)
    assert window._selected_layers() == ()
    qtbot.waitUntil(lambda: plot_ready() and window.preview_stack.currentWidget() is window.preview_hint, timeout=6000)
    assert not window.preview.isVisible()
    assert "No PCB layers are visible" in window.preview_hint.text()
    assert window._selected_layers(interactive=False) == printed_layers

    qtbot.mouseClick(select_all, Qt.MouseButton.LeftButton)
    selected = set(window._selected_layers())
    assert selected == set(window._layer_actions)
    assert {"In1.Cu", "User.1", "Edge.Cuts"} <= selected
    qtbot.waitUntil(lambda: plot_ready() and window.preview.isVisible()
                    and {"In1.Cu", "User.1", "Edge.Cuts"} <= plotted_layers(), timeout=6000)
    assert window._selected_layers(interactive=False) == printed_layers
    assert board.read_bytes() == original
    assert not errors


def test_commands_validate_geometry_and_preserve_quoted_labels():
    assert parse_pcb_command('text 3 4 "The title"', "Dwgs.User").arguments["text"] == "The title"
    assert parse_pcb_command("circle 1 2 4", "Cmts.User").arguments["points"] == ((1., 2.), (5., 2.))
    assert parse_pcb_command("rotate ccw", "Edge.Cuts").arguments == (False,)
    for source in ("line 1 2 3", "circle 1 2 0", "move nan 4", "polygon 1 2 3 4", "unknown"):
        with pytest.raises(ValueError):
            parse_pcb_command(source, "Dwgs.User")
