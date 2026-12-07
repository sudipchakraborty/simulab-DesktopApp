"""@brief Pad bounding spans used by the footprint pitch and edge-gap controls."""

from math import cos, radians, sin


def pad_half_span(pad, axis: str) -> float:
    """@brief Project a regular pad edge onto one footprint axis.
    @param pad Physical pad with shape, width, height, and rotation in degrees.
    @param axis Either x or y in footprint coordinates.
    @return Half of the projected pad width in millimetres.
    """
    if axis not in ("x", "y"):
        raise ValueError("Choose the X or Y footprint axis.")
    width, height = pad.width / 2, pad.height / 2
    angle = radians(pad.rotation)
    horizontal, vertical = abs(cos(angle)), abs(sin(angle))
    if axis == "y":
        horizontal, vertical = vertical, horizontal
    if pad.shape == "circle":
        return width
    if pad.shape == "oval":
        radius = min(width, height)
    elif pad.shape == "roundrect":
        ratio = getattr(pad, "corner_ratio", None)
        radius = 2 * min(width, height) * (0.25 if ratio is None else ratio)
    else:
        radius = 0
    return (width - radius) * horizontal + (height - radius) * vertical + radius
