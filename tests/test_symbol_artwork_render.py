"""Render authored symbols through the native scene and verify their wire anchors."""

import pytest

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTransform

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene


def _scene(symbol, pins, *, rotation=0):
    registry = create_registry()
    registry.register("authored-test-led", {
        "name": "Authored LED",
        "engineKind": "led",
        "pins": [{"id": pin, "side": side} for pin, side in pins],
        "symbol": {"width": 200, "height": 100, "shape": "none", "bodyColor": "#123456", **symbol},
    })
    scene = CircuitScene(registry)
    component = registry.create("authored-test-led", 25, 40)
    component["rotation"] = rotation
    scene.set_project({**scene.project, "components": [component]})
    return scene, component["id"]


def _render(scene):
    image = QImage(260, 180, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    try:
        bounds = QRectF(image.rect())
        scene.render(painter, bounds, bounds)
    finally:
        painter.end()
    return image


def test_bodyless_authored_primitives_scale_to_explicit_width_and_height(qapp):
    scene, _ = _scene({"artwork": [
        {"kind": "line", "points": [[.1, .25], [.9, .25]], "stroke": "#126868", "width": 4},
        {"kind": "rectangle", "points": [[.28, .59], [.15, .45]], "fill": "#180ece"},
        {"kind": "ellipse", "points": [[.3, .48], [.6, .78]], "fill": "#f32834"},
        {"kind": "polygon", "points": [[.65, .48], [.85, .48], [.75, .85]], "fill": "#347728"},
    ]}, [])
    image = _render(scene)
    background = _render(CircuitScene(create_registry()))
    assert image.pixelColor(60, 65) == QColor("#126868")
    for interior in ((70, 90), (117, 102), (175, 100)):
        assert image.pixelColor(*interior) == background.pixelColor(*interior)
    for outline in ((66, 85), (115, 88), (175, 88)):
        assert image.pixelColor(*outline) != background.pixelColor(*outline)
    assert image.pixelColor(45, 55) == background.pixelColor(45, 55)


@pytest.mark.parametrize("kind", ["max485", "uno", "authored"])
def test_schematic_body_keeps_the_grid_visible_when_selected(qapp, kind):
    if kind == "authored":
        scene, component_id = _scene({"shape": "rectangle", "bodyColor": "#ffffff"}, [])
    else:
        registry = create_registry()
        scene = CircuitScene(registry)
        component = registry.create(kind, 40, 40)
        scene.set_project({**scene.project, "components": [component]})
        component_id = component["id"]

    background = _render(CircuitScene(create_registry()))
    assert background.pixelColor(80, 80) != background.pixelColor(81, 81)
    regular = _render(scene)
    scene.select_components([component_id])
    selected = _render(scene)
    for image in (regular, selected):
        assert image.pixelColor(80, 80) == background.pixelColor(80, 80)
        assert image.pixelColor(81, 81) == background.pixelColor(81, 81)
        assert image.pixelColor(80, 40) != background.pixelColor(80, 40)
    assert selected.pixelColor(80, 40) != regular.pixelColor(80, 40)


def test_shifted_generated_body_renders_past_the_nominal_frame(qapp):
    scene, component_id = _scene({"shape": "rectangle", "bodyBounds": [-.1, .05, .9, 1.05],
                                  "bodyOutlineColor": "#126868", "outlineWidth": 4}, [])
    symbol = scene.parts[component_id]
    assert symbol.boundingRect().left() <= -22
    assert _render(scene).pixelColor(5, 80) == QColor("#126868")


def test_schematic_matrix_shows_grid_under_inactive_pixels(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    background = _render(scene)
    panel = registry.create("p10-panel", 33, 23)
    scene.set_project({**scene.project, "components": [panel]})
    scene.apply_projection({"components": {panel["id"]: {"values": {"pixels": "10"}}}})

    image = _render(scene)
    assert image.pixelColor(80, 94) == QColor("#ff574e")
    assert image.pixelColor(100, 100) == background.pixelColor(100, 100)
    assert image.pixelColor(101, 101) == background.pixelColor(101, 101)


def test_symbol_render_displays_open_path_and_text_without_closing_the_path(qapp):
    scene, _ = _scene({"artwork": [
        {"kind": "polyline", "points": [[.1, .22], [.25, .65], [.4, .22]], "stroke": "#e25d77", "width": 4},
        {"kind": "text", "points": [[.5, .2], [.9, .55]], "text": "A", "stroke": "#328def"},
    ]}, [])
    image = _render(scene)
    assert image.pixelColor(75, 105) == QColor("#e25d77")
    assert image.pixelColor(75, 62) != QColor("#e25d77")
    assert any(image.pixelColor(x, y) == QColor("#328def")
               for x in range(125, 205) for y in range(60, 95))


def test_empty_bodyless_symbol_remains_selectable_without_default_card_or_glyph(qapp):
    scene, component_id = _scene({}, [("A", "left"), ("K", "right")])
    item = scene.parts[component_id]
    image = _render(scene)
    body_interior = QRectF(50, 50, 150, 80).toRect()
    assert image.copy(body_interior) == _render(CircuitScene(create_registry())).copy(body_interior)
    assert scene.itemAt(QPointF(125, 90), QTransform()) is item


def test_adding_the_first_shape_to_a_card_keeps_existing_side_pin_anchors(qapp):
    definition = {"shape": "rectangle", "height": 0}
    pins = [("A", "left"), ("K", "right")]
    before, before_id = _scene(definition, pins)
    after, after_id = _scene({**definition, "artwork": [{"kind": "line", "points": [(0, .453125), (1, .453125)]}]}, pins)
    for pin_id in ("A", "K"):
        prior = before.pin_position({"componentId": before_id, "pinId": pin_id})
        assert after.pin_position({"componentId": after_id, "pinId": pin_id}) == prior


def test_placed_top_and_bottom_terminals_rotate_around_the_authored_dimensions(qapp):
    scene, component_id = _scene({"leadLength": 18},
                               [("R", "top"), ("G", "top"), ("B", "top"), ("K", "bottom")], rotation=90)
    for pin_id, expected in {"R": (193, 40), "G": (193, 90), "B": (193, 140), "K": (57, 90)}.items():
        assert scene.pin_position({"componentId": component_id, "pinId": pin_id}) == QPointF(*expected)
    source = {"componentId": component_id, "pinId": "R"}
    destination = {"componentId": component_id, "pinId": "K"}
    scene.connect_pins(source, destination)
    path = next(iter(scene.wires.values())).path()
    assert path.pointAtPercent(0) == QPointF(193, 40)
    assert path.pointAtPercent(1) == QPointF(57, 90)


def test_live_rgb_projection_colors_only_the_active_authored_channel(qapp):
    rows = [("R", .2, "#9a283c"), ("G", .5, "#26773f"), ("B", .8, "#326c9e")]
    scene, component_id = _scene({"artwork": [
        {"kind": "ellipse", "points": [[x - .08, .35], [x + .08, .65]], "fill": color, "channel": pin}
        for pin, x, color in rows
    ]}, [("R", "top"), ("G", "top"), ("B", "top"), ("K", "bottom")])
    scene.apply_projection({"components": {component_id: {"values": {"channels": {"G": {"lit": True},
                                                                                   "R": {"lit": False}}}}}})
    image = _render(scene)
    assert image.pixelColor(65, 90) == QColor("#585858")
    assert image.pixelColor(125, 90).lightness() > QColor("#26773f").lightness()
    assert image.pixelColor(185, 90) == QColor("#585858")


def test_builtin_rgb_uses_native_artwork_and_terminal_layout(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    component = registry.create("rgb-led-common-cathode", 10, 5)
    scene.set_project({**scene.project, "components": [component]})
    image = _render(scene)
    assert image.pixelColor(56, 52) == QColor("#585858")
    assert image.pixelColor(102, 52) == QColor("#585858")
    assert image.pixelColor(148, 52) == QColor("#585858")
    assert scene.pin_position({"componentId": component["id"], "pinId": "K"}) == QPointF(102, 131)


@pytest.mark.parametrize("kind", ["rgb-led-common-cathode", "led-bicolor-antiparallel",
                                  "led-bicolor-common-cathode", "led-bicolor-common-anode"])
def test_stock_multi_die_led_only_colors_the_driven_channel(kind, qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    part = registry.create(kind, 10, 12)
    scene.set_project({**scene.project, "components": [part]})
    item = scene.parts[part["id"]]
    centers = {}
    for shape in registry.get(kind)["symbol"]["artwork"]:
        if shape["kind"] == "polygon" and shape.get("channel"):
            x, y = map(sum, zip(*shape["points"], strict=True))
            count = len(shape["points"])
            centers[shape["channel"]] = item.mapToScene(QPointF(x * item.width / count, y * item.height / count)).toPoint()
    assert set(centers) == ({"R", "G", "B"} if kind.startswith("rgb") else {"R", "G"})
    for driven in centers:
        scene.apply_projection({"ledStates": {part["id"]: True}, "components": {part["id"]: {"values": {
            "channels": {driven: {"lit": True}},
        }}}})
        image = _render(scene)
        for channel, point in centers.items():
            pixel = image.pixelColor(point)
            if channel == driven:
                rgb = dict(zip("RGB", (pixel.red(), pixel.green(), pixel.blue()), strict=True))
                selected = rgb.pop(channel)
                assert selected > max(rgb.values()) + 70
            else:
                assert pixel == QColor("#585858")


@pytest.mark.parametrize(("kind", "values", "active", "inactive", "on_color", "off_color"), [
    ("fnd-common-anode", {"segments": "A"}, (80, 54), (98, 65), "#ff655e", "#585858"),
    ("p10-panel", {"pixels": "10"}, (39, 60), (43, 60), "#ff574e", "#303030"),
    ("p15-panel", {"pixels": "20"}, (37, 37), (39, 37), "#00ff00", "#303030"),
])
def test_led_displays_leave_unlit_elements_neutral(qapp, kind, values, active, inactive, on_color, off_color):
    from simulab_desktop.ui.native_part_symbols import paint_native_symbol

    image = QImage(160, 160, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    try:
        assert paint_native_symbol(painter, kind, 80, 80, values, {})
    finally:
        painter.end()
    assert image.pixelColor(*active) == QColor(on_color)
    assert image.pixelColor(*inactive) == QColor(off_color)
