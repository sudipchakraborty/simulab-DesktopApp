"""@brief Board-space geometry for an interactive manual copper route."""

from math import copysign


def route_leg(start, end, *, diagonal_first: bool) -> tuple:
    """@brief Connect two board points using one orthogonal leg and one 45-degree leg.
    @param start Starting (x, y) in millimeters.
    @param end Final (x, y) in millimeters.
    @param diagonal_first Start with the diagonal segment when a corner is needed.
    @return Successive points excluding the start. Straight, diagonal and zero-length legs need no elbow.
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    if start == end:
        return ()
    diagonal = min(abs(dx), abs(dy))
    if diagonal <= .0005 or abs(abs(dx) - abs(dy)) <= .0005:
        return (end,)
    x, y = copysign(diagonal, dx), copysign(diagonal, dy)
    corner = (start[0] + x, start[1] + y) if diagonal_first else (end[0] - x, end[1] - y)
    return ((round(corner[0], 6), round(corner[1], 6)), end)


def route_segments(start, end, layer, width, waypoints=(), transitions=()) -> tuple[dict, ...]:
    """@brief Describe a manual route's nonzero copper legs for previewing on a board canvas.
    @param start First pad position (x, y) in millimeters.
    @param end Last pad position (x, y) in millimeters.
    @param layer Layer of the first leg.
    @param width Track width in millimeters.
    @param waypoints Intermediate board positions in order.
    @param transitions Pairs mapping a waypoint index to the copper layer of the next leg.
    @return Straight track geometry in route order.
    """
    result = []
    changes = dict(transitions)
    for index, point in enumerate((*waypoints, end)):
        if point != start:
            result.append({"start": start, "end": point, "width": width, "layer": layer})
        start, layer = point, changes.get(index, layer)
    return tuple(result)
