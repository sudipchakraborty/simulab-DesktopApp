"""@brief Parse the PCB command line into native editor operations."""

from dataclasses import dataclass
from math import isfinite
import shlex


COMMAND_HELP = (
    'line x1 y1 x2 y2 · rect x1 y1 x2 y2 · circle x y radius · '
    'arc x1 y1 xm ym x2 y2 · polygon x1 y1 x2 y2 x3 y3 … · text x y "label" · '
    'move dx dy · rotate [cw|ccw] · copy · paste · delete · undo · redo · fit · drc. '
    'Coordinates and dimensions are in millimetres. Drawings use the sidebar layer.'
)
_ACTIONS = {"copy", "paste", "delete", "undo", "redo", "fit", "drc", "help"}


@dataclass(frozen=True)
class PcbCommand:
    """@brief A validated canvas command and its native arguments."""

    name: str
    arguments: tuple | dict = ()


def _numbers(values):
    try:
        numbers = tuple(float(value) for value in values)
    except ValueError as error:
        raise ValueError("Use numeric coordinates and dimensions in millimetres.") from error
    if not all(isfinite(value) for value in numbers):
        raise ValueError("Coordinates and dimensions must be finite.")
    return numbers


def parse_pcb_command(source: str, layer: str) -> PcbCommand:
    """@brief Parse a command with quoted labels and millimetre coordinates.
    @param source Text entered in the PCB command line.
    @param layer Current drawing layer from the host editor.
    @return Validated edit request or editor action.
    """
    tokens = shlex.split(source)
    if not tokens:
        raise ValueError("Enter a PCB command or type help.")
    command, *parameters = tokens
    command = command.casefold()
    if command in _ACTIONS:
        if parameters:
            raise ValueError(f"{command} takes no arguments.")
        return PcbCommand(command)
    if command == "move":
        if len(parameters) != 2:
            raise ValueError("Use move dx dy to move the selected objects.")
        return PcbCommand(command, _numbers(parameters))
    if command == "rotate":
        direction = parameters[0].casefold() if parameters else "cw"
        if len(parameters) > 1 or direction not in ("cw", "ccw"):
            raise ValueError("Use rotate cw or rotate ccw for a 90-degree rotation.")
        return PcbCommand(command, (direction == "cw",))
    return _draw_command(command, parameters, layer)


def _draw_command(command, parameters, layer):
    kind = "rectangle" if command == "rect" else command
    if kind == "text":
        if len(parameters) < 3:
            raise ValueError('Use text x y "label".')
        coordinates = _numbers(parameters[:2])
        extra = {"text": " ".join(parameters[2:])}
    elif kind in ("line", "rectangle", "circle", "arc", "polygon", "polyline"):
        count = {"line": 4, "rectangle": 4, "circle": 3, "arc": 6}.get(kind)
        if count is not None and len(parameters) != count:
            raise ValueError(f"{command} needs {count} numeric arguments. Type help for the syntax.")
        if count is None and (len(parameters) < (6 if kind == "polygon" else 4) or len(parameters) % 2):
            raise ValueError(f"Provide a pair of x and y coordinates for each {kind} vertex.")
        coordinates = _numbers(parameters)
        extra = {}
        if kind == "circle":
            x, y, radius = coordinates
            if radius <= 0:
                raise ValueError("Circle radius must be positive.")
            coordinates = x, y, x + radius, y
    else:
        raise ValueError(f"Unknown PCB command {command!r}. Type help for available commands.")
    points = tuple(zip(coordinates[::2], coordinates[1::2]))
    return PcbCommand("draw", {"operation": "draw-artwork", "kind": kind, "layer": layer,
                                "points": points, **extra})
