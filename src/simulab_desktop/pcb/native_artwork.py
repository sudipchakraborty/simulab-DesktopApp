"""@brief Validate and serialize graphical annotations in an ordinary PCB document."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from math import atan2, degrees, dist, isfinite
from struct import unpack_from
from uuid import uuid4

from .native_document import Node, arc_geometry, atom, board_layers, point, quoted


_GRAPHIC_LAYERS = {"Dwgs.User", "Cmts.User", "F.SilkS", "B.SilkS", "F.Fab", "B.Fab", "Edge.Cuts"}
_POINTS = {"line": 2, "rectangle": 2, "circle": 2, "arc": 3, "text": 1, "image": 1, "dimension": 2}
_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
MAX_REFERENCE_IMAGE_BYTES = 5 * 1024 * 1024
MAX_REFERENCE_IMAGE_MM = 5000.


def artwork_layers(layers):
    """@brief Return enabled layers suitable for graphical annotations, in preferred order."""
    return tuple(sorted((layer for layer in layers if layer in _GRAPHIC_LAYERS or layer.startswith("User.")),
                        key=lambda layer: (layer != "Dwgs.User", layer == "Edge.Cuts", layer)))


def _number(value, label, minimum, maximum):
    if type(value) not in (int, float) or not isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g} mm.")
    return float(value)


def _coordinates(kind, request):
    points = request.get("points", ())
    if not isinstance(points, (tuple, list)) or len(points) > 512:
        raise ValueError("Draw with between 1 and 512 points.")
    if (kind == "polyline" and len(points) < 2) or (kind == "polygon" and len(points) < 3):
        raise ValueError(f"Add more vertices to the {kind}.")
    if kind in _POINTS and len(points) != _POINTS[kind]:
        raise ValueError(f"Place {_POINTS[kind]} points for this drawing tool.")
    coordinates = []
    for coordinate in points:
        if not isinstance(coordinate, (tuple, list)) or len(coordinate) != 2:
            raise ValueError("Each point requires two board coordinates.")
        coordinates.append(tuple(_number(value, "Coordinate", -2000., 2000.) for value in coordinate))
    if len(set(coordinates)) < len(coordinates):
        raise ValueError("Choose distinct drawing points.")
    return coordinates


def _field(tag, values):
    return Node(tag, tuple(atom(value) for value in values))


def _graphic(tag, geometry, layer, width, *, fill=False):
    stroke = Node("stroke", (_field("width", (width,)), Node("type", (atom("solid"),))))
    fields = [*geometry, stroke]
    if fill:
        fields.append(Node("fill", (atom("no"),)))
    fields.append(Node("layer", (quoted(layer),)))
    return Node("gr_" + tag, fields)


def _label(text, location, height, layer, angle=0.):
    font = Node("font", (_field("size", (height, height)), _field("thickness", (height * .15,))))
    justify = (Node("justify", (atom("mirror"),)),) if layer.startswith("B.") else ()
    return Node("gr_text", (quoted(text), _field("at", (*location, angle)), Node("layer", (quoted(layer),)),
                            Node("effects", (font, *justify))))


def _dimension(points, layer, width):
    first, last = points
    distance = dist(first, last)
    dx, dy = last[0] - first[0], last[1] - first[1]
    nx, ny = -dy / distance, dx / distance
    tick = min(.7, distance / 5.)
    height = max(.5, min(1., distance / 3.))
    angle = (-degrees(atan2(dy, dx)) + 90.) % 180. - 90.
    offset = -height if dx >= 0 else height
    midpoint = ((first[0] + last[0]) / 2. + offset * nx, (first[1] + last[1]) / 2. + offset * ny)
    geometry = [_graphic("line", (_field("start", first), _field("end", last)), layer, width)]
    for x, y in points:
        a, b = (x - tick * nx, y - tick * ny), (x + tick * nx, y + tick * ny)
        geometry.append(_graphic("line", (_field("start", a), _field("end", b)), layer, width))
    geometry.append(_label(f"{distance:.3f}".rstrip("0").rstrip(".") + " mm", midpoint, height, layer, angle))
    return geometry


def _png_geometry(data, version):
    if not isinstance(data, bytes) or not 45 <= len(data) <= MAX_REFERENCE_IMAGE_BYTES or not data.startswith(_PNG_HEADER):
        raise ValueError("Choose a raster image that fits within 5 MB when stored as PNG.")
    if data[12:16] != b"IHDR" or unpack_from(">I", data, 8)[0] != 13:
        raise ValueError("The reference image has an invalid PNG header.")
    width, height = unpack_from(">II", data, 16)
    if not width or not height or width * height > 16_777_216:
        raise ValueError("The reference image dimensions are unsupported.")
    offset = 33
    ppi = 300
    while offset + 12 <= len(data):
        length = unpack_from(">I", data, offset)[0]
        chunk = data[offset + 4:offset + 8]
        if length > len(data) - offset - 12:
            raise ValueError("The reference image has an incomplete PNG chunk.")
        if chunk == b"pHYs" and length == 9 and data[offset + 16] == 1:
            ppm = unpack_from(">I", data, offset + 8)[0]
            if ppm > 100:
                # Older PCB formats rounded down to integral pixels per centimetre first.
                ppi = round((ppm // 100) * 2.54) if version < 20260623 else round(ppm * .0254)
        if chunk in (b"IDAT", b"IEND"):
            break
        offset += length + 12
    return width, height, max(1, ppi)


def _board_version(document):
    version = document.get("version")
    return version.number(default=20260206) if version else 20260206


def _png_payload(data):
    encoded = b64encode(data).decode("ascii")
    return tuple(quoted(encoded[index:index + 76]) for index in range(0, len(encoded), 76))


def _image_node(request, location, layer, version):
    data = request.get("png")
    width, _, ppi = _png_geometry(data, version)
    width_mm = _number(request.get("image_width", 20.), "Image width", .1, 500.)
    scale = width_mm * ppi / (25.4 * width)
    fields = (_field("at", location), Node("layer", (quoted(layer),)), _field("scale", (scale,)),
              Node("data", _png_payload(data)))
    return Node("image", fields)


def resize_artwork_image(document, image, *, size, center, axis, png):
    """@brief Persist an edge stretch as a standard KiCad image with a resampled bitmap.
    @param document Owning board, used for the image resolution rules of its file version.
    @param image Image expression whose identity and presentation fields are retained.
    @param size Requested physical width and height in millimetres.
    @param center New image center in board coordinates.
    @param axis The local image axis stretched by the gesture, either x or y.
    @param png Resampled PNG with the requested physical aspect ratio rounded to pixels.
    """
    if axis not in ("x", "y"):
        raise ValueError("Choose a horizontal or vertical image edge to stretch.")
    if not isinstance(size, (tuple, list)) or len(size) != 2:
        raise ValueError("Provide the width and height of the resized image.")
    if not isinstance(center, (tuple, list)) or len(center) != 2:
        raise ValueError("Provide the board coordinates of the resized image center.")
    dimensions = tuple(_number(value, "Image dimension", 0., MAX_REFERENCE_IMAGE_MM) for value in size)
    if not all(dimensions):
        raise ValueError("The resized image must have a positive width and height.")
    position = tuple(atom(_number(value, "Image center coordinate", -100000., 100000.)) for value in center)
    width, height, ppi = _png_geometry(png, _board_version(document))
    pixels = (width, height)
    retained_axis = 1 if axis == "x" else 0
    # KiCad has a single scale. Derive it from the edge dimension that stayed fixed.
    mm_per_pixel = dimensions[retained_axis] / pixels[retained_axis]
    scale = atom(mm_per_pixel * ppi / 25.4)
    saved_mm_per_pixel = 25.4 / ppi * float(scale)
    if not 0. < max(pixels) * saved_mm_per_pixel <= MAX_REFERENCE_IMAGE_MM:
        raise ValueError("The resized image would be outside the supported board dimensions.")

    payload = _png_payload(png)
    if at := image.get("at"):
        at.items[:2] = position
    else:
        image.set("at", *position)
    image.set("scale", scale)
    image.set("data", *payload)


def draw_board_artwork(document, request):
    """@brief Append validated, layer-specific drawing items to a draft PCB transaction.

    @param document Parsed, writable native PCB document.
    @param request Tool kind, drawing layer, board points, and optional width, label or image data.
    @return Native editing result with whether the board changed and the number of items created.
    """
    kind = request.get("kind")
    if kind not in (*_POINTS, "polygon", "polyline"):
        raise ValueError("Choose a supported PCB drawing tool.")
    layer = request.get("layer", "Dwgs.User")
    if layer not in artwork_layers(board_layers(document)) or layer == "Edge.Cuts" and kind in ("text", "image", "dimension"):
        raise ValueError("Choose an enabled drawing layer for this item.")
    coordinates = _coordinates(kind, request)
    width = _number(request.get("width", .15), "Stroke width", .01, 8.)
    board_version = _board_version(document)
    if kind == "image":
        items = [_image_node(request, coordinates[0], layer, board_version)]
    elif kind == "text":
        text = request.get("text", "")
        if not isinstance(text, str) or not text.strip() or len(text) > 240 or not text.isprintable():
            raise ValueError("Enter a label with 1 to 240 printable characters.")
        height = _number(request.get("text_height", 1.5), "Text height", .2, 100.)
        items = [_label(text.strip(), coordinates[0], height, layer)]
    elif kind == "dimension":
        items = _dimension(coordinates, layer, width)
    elif kind in ("line", "polyline"):
        items = [_graphic("line", (_field("start", a), _field("end", b)), layer, width)
                 for a, b in zip(coordinates, coordinates[1:])]
    elif kind == "polygon":
        area = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(coordinates, coordinates[1:] + coordinates[:1]))
        if abs(area) < 1e-9:
            raise ValueError("Choose polygon points enclosing an area.")
        items = [_graphic("poly", (Node("pts", (_field("xy", p) for p in coordinates)),), layer, width, fill=True)]
    else:
        tag = "rect" if kind == "rectangle" else kind
        keys = ("center", "end") if kind == "circle" else ("start", "mid", "end") if kind == "arc" else ("start", "end")
        if kind == "arc" and arc_geometry(*coordinates) is None:
            raise ValueError("Choose three points that form an arc.")
        if kind == "rectangle" and any(coordinates[0][i] == coordinates[1][i] for i in (0, 1)):
            raise ValueError("Choose opposite corners of a rectangle with area.")
        items = [_graphic(tag, (_field(key, p) for key, p in zip(keys, coordinates)), layer, width, fill=kind != "arc")]
    for item in items:
        identifier = str(uuid4())
        if board_version < 20240101:
            item.set("tstamp", atom(identifier))
        else:
            item.set("uuid", quoted(identifier))
    document.items.extend(items)
    return {"changed": True, "items_added": len(items), "kind": kind, "layer": layer}


def inspect_artwork_images(document):
    """@brief Read valid embedded PNG references with their board-space display dimensions."""
    board_version = _board_version(document)
    for item in document.all("image"):
        data = item.get("data")
        if data is None or sum(len(token) for token in data.items if isinstance(token, str)) > MAX_REFERENCE_IMAGE_BYTES * 4 // 3 + 4:
            continue
        payload = "".join(token for token in data.items if isinstance(token, str))
        try:
            png = b64decode(payload, validate=True)
            pixels_x, pixels_y, ppi = _png_geometry(png, board_version)
        except (Base64Error, ValueError):
            continue
        scale = item.get("scale")
        mm_per_pixel = 25.4 / ppi * (scale.number(default=1.) if scale else 1.)
        width, height = pixels_x * mm_per_pixel, pixels_y * mm_per_pixel
        if not 0. < width <= MAX_REFERENCE_IMAGE_MM or not 0. < height <= MAX_REFERENCE_IMAGE_MM:
            continue
        layer, angle, opacity = (item.get(field) for field in ("layer", "rotate", "opacity"))
        yield {"center": point(item.get("at")), "width": width, "height": height, "payload": payload,
               "layer": layer.value() if layer else "Dwgs.User", "angle": angle.number() if angle else 0.,
               "opacity": max(0., min(1., opacity.number(default=1.))) if opacity else 1., "uuid": item.identity}
