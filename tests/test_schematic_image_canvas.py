"""Exercise image placement, the clipboard, and portable workspace persistence."""

import pytest
from PySide6.QtCore import QMimeData, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QToolButton

from simulab_desktop.core.documents import load_document_snapshot
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.schematic_images import SchematicImageLibrary


class _LocalClipboard(QObject):
    dataChanged = Signal()

    def __init__(self):
        super().__init__()
        self._mime = QMimeData()

    def setImage(self, image):
        mime = QMimeData()
        mime.setImageData(image)
        self.setMimeData(mime)

    def setMimeData(self, mime):
        self._mime = mime
        self.dataChanged.emit()

    def mimeData(self):
        return self._mime

    def image(self):
        return QImage(self._mime.imageData()) if self._mime.hasImage() else QImage()


def test_image_tool_places_copies_moves_and_reopens_a_local_image(qtbot, tmp_path, monkeypatch):
    clipboard = _LocalClipboard()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    photo = QImage(180, 90, QImage.Format.Format_RGB32)
    photo.fill(QColor("steelblue"))
    source = tmp_path / "resistor.png"
    assert photo.save(str(source))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))

    window = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    assert window.quick_parts_action.isChecked()
    tool = window.quick_parts.findChild(QToolButton, "quick-part-schematic-image")
    assert tool is not None and not tool.icon().isNull()
    qtbot.mouseClick(tool, Qt.MouseButton.LeftButton)
    view, scene = window.view, window.scene
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    target = view.mapFromScene(QPointF(470, 290))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=target)
    original, = window.project["images"]
    assert (original["width"], original["height"]) == (228, 114)
    assert not scene.images[original["id"]].pixmap().isNull()
    assert scene.selected_images() == [original["id"]]

    qtbot.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.image().size() == photo.size()
    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    duplicate = window.project["images"][1]
    assert duplicate["id"] != original["id"] and duplicate["asset"] == original["asset"]
    assert duplicate["position"] != original["position"]

    item = scene.images[duplicate["id"]]
    start = view.mapFromScene(item.sceneBoundingRect().center())
    finish = view.mapFromScene(item.sceneBoundingRect().center() + QPointF(115, 30))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), finish)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=finish)
    assert window.project["images"][1]["position"] != duplicate["position"]
    saved_images = window.project["images"]

    path = tmp_path / "project" / "schematic.sml"
    assert window.save_to(path)
    assert not (path.parent / "images").exists()
    snapshot = load_document_snapshot(path, window.registry)
    assert set(snapshot.assets) == {original["asset"]}
    copied_path = tmp_path / "copy" / path.name
    copied_path.parent.mkdir()
    copied_path.write_bytes(path.read_bytes())
    reopened = MainWindow(create_registry(), data_dir=tmp_path / "clean-profile", restore=False)
    qtbot.addWidget(reopened, before_close_func=lambda widget: setattr(widget, "dirty", False))
    assert reopened.open_path(copied_path, confirm=False)
    assert reopened.project["images"] == saved_images
    assert len(reopened.scene.images) == 2
    for item in reopened.scene.images.values():
        assert item.pixmap().size() == photo.size()
        assert item.pixmap().toImage().pixelColor(20, 20) == QColor("steelblue")

    window.new_project()
    clipboard.setImage(photo)
    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    pasted, = window.project["images"]
    assert pasted["asset"] == original["asset"]
    window.undo()
    assert not window.project.get("images")


def test_images_are_omitted_from_simulation_identity_and_browser_export(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    image = QImage(60, 60, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    clean = window._circuit_content(window.project)
    window._place_schematic_image(image, QPointF(130, 170))
    assert window._circuit_content(window.project) == clean
    assert "images" not in registry.browser_project(window.project)


def test_an_unavailable_image_does_not_prevent_recovery_of_healthy_assets(qapp, tmp_path):
    image = QImage(20, 10, QImage.Format.Format_RGB32)
    image.fill(QColor("orange"))
    workspace = tmp_path / "saved"
    recovery = tmp_path / "profile"
    asset = SchematicImageLibrary(workspace).add(image)
    library = SchematicImageLibrary(recovery)
    library.set_source(workspace)
    corrupt = recovery / asset
    corrupt.parent.mkdir(parents=True)
    corrupt.write_bytes(b"invalid PNG")
    assert library.image(asset).size() == image.size()

    missing = "images/" + "0" * 64 + ".png"
    project = {"images": [{"asset": missing}, {"asset": asset}]}
    with pytest.raises(ValueError, match="missing"):
        library.stage_referenced(project)
    assert corrupt.read_bytes() == (workspace / asset).read_bytes()

@pytest.fixture
def image_editor(qtbot, tmp_path, monkeypatch):
    clipboard = _LocalClipboard()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    window = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    artwork = QImage(80, 40, QImage.Format.Format_ARGB32)
    artwork.fill(QColor("orange"))
    return window, clipboard, artwork


@pytest.mark.parametrize("command", ["paste", "duplicate"])
@pytest.mark.parametrize("include_part", [False, True])
def test_image_group_copy_preserves_selection_and_offsets(image_editor, command, include_part):
    window, clipboard, artwork = image_editor
    asset = window._schematic_images.add(artwork)
    window._insert_schematic_image(asset, 240, 120, QPointF(100, 120))
    window._insert_schematic_image(asset, 40, 20, QPointF(350, 180))
    if include_part:
        window.place_component("resistor", 50, 50)
    window._canvas_command("select_all")
    if command == "paste":
        window._canvas_command("copy")
    window._canvas_command(command)
    assert len(window.project["images"]) == 4
    assert len(window.scene.selected_images()) == 2
    assert len(window.scene.selected_components()) == int(include_part)
    first, second = window.project["images"][-2:]
    assert (first["width"], second["width"]) == (240, 40)
    dx = first["position"]["x"] - 100
    dy = first["position"]["y"] - 120
    assert dx > 0 and dy > 0
    assert second["position"] == {"x": 350 + dx, "y": 180 + dy}
    if include_part:
        assert window.project["components"][-1]["position"] == {"x": 50 + dx, "y": 50 + dy}
    window.undo()
    assert len(window.project["images"]) == 2


def test_native_image_copy_preserves_dimensions_until_external_clipboard_changes(image_editor):
    window, clipboard, artwork = image_editor
    asset = window._schematic_images.add(artwork)
    window._insert_schematic_image(asset, 240, 120, QPointF(100, 120))
    window._canvas_command("copy")
    assert clipboard.image().size() == artwork.size()
    window._canvas_command("paste")
    assert window.project["images"][-1]["width"] == 240
    window._canvas_command("paste")
    assert window.project["images"][-1]["position"] == {"x": 148, "y": 168}
    clipboard.setImage(artwork)
    window._canvas_command("paste")
    assert window.project["images"][-1]["width"] == 228


def test_cancel_second_image_chooser_exits_placement(image_editor, tmp_path, monkeypatch):
    window, _, artwork = image_editor
    path = tmp_path / "source.png"
    assert artwork.save(str(path))
    answers = iter([(str(path), ""), ("", "")])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: next(answers))
    window._begin_component_placement("schematic-image")
    assert window.view.cursor().shape() == Qt.CursorShape.CrossCursor
    window._begin_component_placement("schematic-image")
    assert window.view.cursor().shape() != Qt.CursorShape.CrossCursor
