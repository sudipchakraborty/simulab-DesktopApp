"""@brief Run the offline PCB router and validate its staged KiCad board."""

from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import tempfile

from .kicad import KiCadToolchain, _digest, _execute, _locked, _read_board_path
from .routing import _project_snapshot


_WORKER = Path(__file__).with_name("autorouting_worker.py")
_CONNECTION = "unconnected_items"
_COPPER_VIOLATIONS = frozenset({
    "clearance", "copper_edge_clearance", "hole_clearance", "holes_co_located",
    "hole_near_hole", "hole_to_hole", "shorting_items", "tracks_crossing",
    "track_width", "via_diameter", "via_annular_width", "drill_out_of_range",
    "track_dangling", "via_dangling", "disallowed", "connection_width",
})


@dataclass(frozen=True)
class RoutingResult:
    """@brief Copper and design-rule counts from the validated KiCad board."""

    tracks_added: int
    vias_added: int
    unrouted: int
    violations: int
    length_mm: float
    changed: bool
    errors: int = 0


def _issues(report):
    issues = report.get("violations")
    if not isinstance(issues, list) or not isinstance(report.get(_CONNECTION), list):
        raise ValueError("KiCad returned an incomplete routing design-rule report.")
    return issues


def _significant(issues):
    return Counter(
        (row.get("type"), row.get("description"), tuple(sorted(item.get("uuid", "") for item in row.get("items", ()))))
        for row in issues
        if row.get("severity") == "error" or row.get("type") in _COPPER_VIOLATIONS
    )


def _error_count(issues):
    return sum(row.get("severity") == "error" for row in issues)


def _assert_current(board, snapshot):
    if _locked(board) or any(_digest(path) != digest for path, digest in snapshot.items()):
        raise ValueError("The PCB or its design rules changed during routing. Save and close the editor before retrying.")


def route_board(toolchain: KiCadToolchain, board_path: str | Path) -> RoutingResult:
    """@brief Add only verified copper to a saved PCB using local geometric search.
    @param toolchain Local KiCad interpreter and DRC command.
    @param board_path Saved KiCad PCB. Its companion project and rules apply when present.
    @return Copper counts, route length and final DRC violation count.
    """
    board = _read_board_path(board_path)
    if _locked(board):
        raise ValueError("Save and close this PCB in KiCad before routing.")
    snapshot = {path: _digest(path) for path in (
        board, board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru"),
    )}
    with tempfile.TemporaryDirectory(prefix=".simulab-route-", dir=board.parent) as temporary:
        directory = Path(temporary)
        staged = directory / board.name
        for source, digest in snapshot.items():
            if digest is not None:
                shutil.copyfile(source, directory / source.name)
        _assert_current(board, snapshot)
        before = toolchain.run_drc(staged)
        before_issues = _issues(before)
        missing = before[_CONNECTION]
        if not missing:
            airwires = toolchain.board_airwires(staged)
            if airwires.connections:
                raise ValueError("The KiCad rules suppress some unrouted connections. Enable connectivity checks to route this board.")
            _assert_current(board, snapshot)
            return RoutingResult(0, 0, 0, len(before_issues), 0.0, False, _error_count(before_issues))
        if not _WORKER.is_file():
            raise ValueError("The packaged local routing worker was not found.")
        settings, _ = _project_snapshot(staged.with_suffix(".kicad_pro"))
        response = directory / "routing.json"
        payload = json.dumps({
            "board": str(staged), "connections": missing, "project": settings, "response": str(response),
        }, ensure_ascii=True)
        _execute([toolchain.python, "-X", "utf8", _WORKER], payload=payload, timeout=100)
        result = json.loads(response.read_text(encoding="utf-8"))
        after = toolchain.run_drc(staged)
        after_issues = _issues(after)
        remaining = max(len(after[_CONNECTION]), len(toolchain.board_airwires(staged).connections))
        if remaining:
            raise ValueError(f"KiCad found {remaining} unrouted connection(s) after the routing attempt. The board was preserved.")
        additions = _significant(after_issues) - _significant(before_issues)
        if additions:
            details = ", ".join(str(key[1]) for key in list(additions)[:3])
            raise ValueError(f"KiCad rejected the new copper: {details}. The board was preserved.")
        _assert_current(board, snapshot)
        changed = result["tracks"] > 0 or result["vias"] > 0
        if changed:
            os.replace(staged, board)
        return RoutingResult(
            result["tracks"], result["vias"], remaining, len(after_issues), result["length_mm"], changed,
            _error_count(after_issues),
        )
