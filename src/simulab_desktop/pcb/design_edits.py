"""@brief Validate PCB editing commands independently of the GUI and board storage."""

from collections.abc import Sequence
import math
from pathlib import Path
from typing import Protocol
from uuid import UUID

from .kicad import KiCadToolchain, _digest, _read_board_path


_WORKER = Path(__file__).with_name("design_edit_worker.py")


class BoardEditService(Protocol):
    """@brief File editor accepting validated PCB command requests."""

    def _apply_board_edit(self, board_path, request, *, check_drc=True, worker=None,
                          expected_revision=None, include_revision=False) -> dict: ...


def _id(value: str) -> str:
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Select an item from the saved PCB.") from None


def _dimension(value: float, label: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low:g} and {high:g} mm.")
    return float(value)


def _layer(value: str) -> str:
    if not isinstance(value, str) or not value.endswith(".Cu"):
        raise ValueError("Choose an enabled copper layer.")
    return value


def inspect_design(toolchain: KiCadToolchain, board_path: str | Path) -> dict:
    """@brief Inspect selectable PCB pads, straight tracks and a rectangular outline.
    @param toolchain Local KiCad board adapter.
    @param board_path Saved KiCad board file.
    @return Native item UUIDs, board-space geometry in millimeters, and the inspected board revision.
    """
    board = _read_board_path(board_path)
    revision = _digest(board)
    result = toolchain._board_worker({"operation": "inspect", "input": str(board)}, worker=_WORKER)
    if revision is None or revision != _digest(board):
        raise ValueError("The PCB changed while reading geometry. Refresh the board and try again.")
    return {**result, "revision": revision}


def route_between_pads(
    toolchain: BoardEditService, board_path: str | Path, *, start: str, end: str, layer: str, width: float,
    waypoints: Sequence[Sequence[float]] = (), transitions: Sequence[tuple[int, str]] = (),
    expected_revision: str | None = None, include_revision: bool = False,
) -> dict:
    """@brief Route between two same-net pads using an explicit polyline and optional through-vias.
    @param toolchain Local KiCad board adapter and design-rule checker.
    @param board_path Saved KiCad board file to update.
    @param start Native UUID of the first pad.
    @param end Native UUID of the last pad.
    @param layer Standard KiCad copper layer of the first leg.
    @param width Track width in millimeters.
    @param waypoints Optional intermediate (x, y) board coordinates in millimeters.
    @param transitions Optional (waypoint index, following copper layer) pairs in route order.
    @param expected_revision Optional snapshot revision that protects an in-progress gesture.
    @param include_revision Include the published SHA-256 for subsequent queued work.
    @return Whether the checked route changed the file, segment and via counts, net, layer and length.
    """
    points = []
    if not isinstance(waypoints, Sequence) or len(waypoints) > 256:
        raise ValueError("A manual route supports up to 256 waypoints.")
    for point in waypoints:
        if not isinstance(point, Sequence) or len(point) != 2:
            raise ValueError("Each route waypoint needs an X and Y coordinate.")
        points.append([_dimension(value, "Route coordinate", -2100, 2100) for value in point])
    initial_layer = _layer(layer)
    changes = {}
    previous_layer = initial_layer
    previous_index = -1
    if not isinstance(transitions, Sequence) or len(transitions) > len(points):
        raise ValueError("Place each via at a distinct intermediate waypoint in route order.")
    for transition in transitions:
        if not isinstance(transition, Sequence) or len(transition) != 2:
            raise ValueError("Each via needs a waypoint index and a destination layer.")
        index, next_layer = transition
        if type(index) is not int or not previous_index < index < len(points):
            raise ValueError("Place each via at a distinct intermediate waypoint in route order.")
        destination = _layer(next_layer)
        if destination == previous_layer:
            raise ValueError("A via must change copper layers.")
        changes[index] = destination
        previous_layer, previous_index = destination, index
    request = {"operation": "route", "start": _id(start), "end": _id(end), "layer": initial_layer,
               "width": _dimension(width, "Track width", .01, 20), "waypoints": points,
               "transitions": changes}
    return toolchain._apply_board_edit(board_path, request, worker=_WORKER, expected_revision=expected_revision,
                                       include_revision=include_revision)


def resize_outline(
    toolchain: BoardEditService, board_path: str | Path, *, width: float, height: float,
    expected_revision: str | None = None,
) -> dict:
    """@brief Resize a single rectangular Edge.Cuts outline from its upper-left corner.
    @param toolchain Local KiCad board adapter and design-rule checker.
    @param board_path Saved KiCad board file to update.
    @param width Requested board width in millimeters.
    @param height Requested board height in millimeters.
    @param expected_revision Optional snapshot revision of the selected board.
    @return Whether the outline changed and its validated width and height.
    """
    request = {
        "operation": "resize", "width": _dimension(width, "Board width", 1, 2000),
        "height": _dimension(height, "Board height", 1, 2000),
    }
    return toolchain._apply_board_edit(board_path, request, worker=_WORKER, expected_revision=expected_revision)


def edit_track(
    toolchain: BoardEditService, board_path: str | Path, *, uuid: str, width: float | None = None,
    layer: str | None = None, expected_revision: str | None = None,
) -> dict:
    """@brief Change one unlocked straight track without disconnecting pads.
    @param toolchain Local KiCad board adapter and design-rule checker.
    @param board_path Saved KiCad board file to update.
    @param uuid Native UUID of the selected straight segment.
    @param width Optional replacement width in millimeters.
    @param layer Optional replacement standard copper layer name.
    @param expected_revision Optional snapshot revision of the selected segment.
    @return Whether the change was applied and the resulting width and layer.
    """
    request = {
        "operation": "edit-track", "uuid": _id(uuid),
        "width": _dimension(width, "Track width", .01, 20) if width is not None else None,
        "layer": _layer(layer) if layer is not None else None,
    }
    return toolchain._apply_board_edit(board_path, request, worker=_WORKER, expected_revision=expected_revision)


def move_track(
    service: BoardEditService, board: str | Path, *, uuid: str, dx: float, dy: float,
    expected_revision: str | None = None,
) -> dict:
    """@brief Translate one straight copper track and reroute its links in the native editor.
    @param service Local PCB editor accepting the move-track request.
    @param board Saved PCB file to update.
    @param uuid Native UUID of the selected segment.
    @param dx,dy Board-space displacement in millimetres.
    @param expected_revision Optional board revision captured when starting the drag.
    @return Whether the segment moved and how many fixed copper contacts were reconnected.
    """
    request = {"operation": "move-track", "uuid": _id(uuid),
               "dx": _dimension(dx, "Horizontal track shift", -2000, 2000),
               "dy": _dimension(dy, "Vertical track shift", -2000, 2000)}
    return service._apply_board_edit(board, request, expected_revision=expected_revision)


def delete_track(
    toolchain: BoardEditService, board_path: str | Path, *, uuid: str, expected_revision: str | None = None,
) -> dict:
    """@brief Remove one unlocked straight segment, leaving any new airwires visible.
    @param toolchain Local KiCad board adapter.
    @param board_path Saved KiCad board file to update.
    @param uuid Native UUID of the selected straight segment.
    @param expected_revision Optional snapshot revision of the selected segment.
    @return Whether the selected segment was removed.
    """
    request = {"operation": "delete-track", "uuid": _id(uuid)}
    return toolchain._apply_board_edit(
        board_path, request, check_drc=False, worker=_WORKER, expected_revision=expected_revision,
    )


def unroute_net(
    toolchain: BoardEditService, board_path: str | Path, *, uuid: str, expected_revision: str | None = None,
) -> dict:
    """@brief Remove all tracks and vias on the selected segment's net in one checked revision.
    @param toolchain Local KiCad board adapter.
    @param board_path Saved KiCad board file to update.
    @param uuid Native UUID of a straight segment belonging to the net.
    @param expected_revision Optional snapshot revision of the selected board.
    @return Whether the board changed, the net name and counts of tracks and vias removed.
    """
    return toolchain._apply_board_edit(
        board_path, {"operation": "unroute-net", "uuid": _id(uuid)},
        check_drc=False, worker=_WORKER, expected_revision=expected_revision,
    )
