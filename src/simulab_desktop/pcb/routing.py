"""@brief Read and update the default KiCad net class's routing dimensions."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from ..core.local_files import write_atomic_text
from .kicad import _locked, _read_board_path
from .project import _read_project_bytes, _unique_fields, pcb_project_write


@dataclass(frozen=True)
class RoutingDefaults:
    """@brief Preferred default trace width and copper clearance in millimetres."""

    track_width: float = 0.2
    clearance: float = 0.2

    def __post_init__(self):
        if type(self.track_width) not in (int, float) or not 0.01 <= self.track_width <= 20:
            raise ValueError("Track width must be between 0.01 and 20 mm.")
        if type(self.clearance) not in (int, float) or not 0 <= self.clearance <= 20:
            raise ValueError("Copper clearance must be between 0 and 20 mm.")


def _project_snapshot(path):
    try:
        raw = _read_project_bytes(path)
    except FileNotFoundError:
        return {"meta": {"filename": path.name, "version": 3}}, None
    try:
        data = json.loads(raw, object_pairs_hook=_unique_fields)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ValueError("KiCad project settings are not a readable JSON file.") from error
    if not isinstance(data, dict):
        raise ValueError("KiCad project settings are not a JSON object.")
    return data, sha256(raw).hexdigest()


def _default_class(project):
    settings = project.setdefault("net_settings", {"meta": {"version": 4}, "netclass_patterns": []})
    if not isinstance(settings, dict):
        raise ValueError("KiCad net class settings are invalid.")
    classes = settings.setdefault("classes", [])
    if not isinstance(classes, list) or any(not isinstance(item, dict) for item in classes):
        raise ValueError("KiCad net classes are invalid.")
    defaults = [item for item in classes if item.get("name") == "Default"]
    if len(defaults) > 1:
        raise ValueError("KiCad project contains more than one Default net class.")
    if defaults:
        return defaults[0]
    entry = {"name": "Default"}
    classes.append(entry)
    return entry


def read_routing_defaults(board_path: str | Path) -> tuple[RoutingDefaults, str | None]:
    """@brief Read the default KiCad routing dimensions and the current project revision.
    @param board_path Existing KiCad board with an optional companion project file.
    @return Routing dimensions and a revision to pass to save_routing_defaults.
    """
    path = _read_board_path(board_path).with_suffix(".kicad_pro")
    data, revision = _project_snapshot(path)
    current = _default_class(data)
    initial = RoutingDefaults()
    return RoutingDefaults(current.get("track_width", initial.track_width),
                           current.get("clearance", initial.clearance)), revision


def save_routing_defaults(board_path: str | Path, defaults: RoutingDefaults, expected_revision: str | None) -> Path:
    """@brief Write the Default net class without changing the board or other net classes.
    @param board_path Existing PCB to configure.
    @param defaults Preferred trace width and copper clearance in millimetres.
    @param expected_revision Revision read before editing, or None for a new project file.
    @return Path to the KiCad project that carries the routing settings.
    """
    board = _read_board_path(board_path)
    path = board.with_suffix(".kicad_pro")
    with pcb_project_write(path, expected_revision):
        if _locked(board):
            raise ValueError("Close this PCB in KiCad before saving routing defaults.")
        if path.is_symlink():
            raise ValueError("Routing defaults require a regular KiCad project file.")
        data, _ = _project_snapshot(path)
        board_settings = data.get("board", {})
        design = board_settings.get("design_settings", {}) if isinstance(board_settings, dict) else {}
        limits = design.get("rules", {}) if isinstance(design, dict) else {}
        if isinstance(limits, dict):
            for key, chosen, name in (("min_track_width", defaults.track_width, "track width"),
                                      ("min_clearance", defaults.clearance, "copper clearance")):
                minimum = limits.get(key)
                if type(minimum) in (int, float) and chosen < minimum:
                    raise ValueError(f"Default {name} must meet the board minimum of {minimum:g} mm.")
        net_class = _default_class(data)
        net_class.update(track_width=defaults.track_width, clearance=defaults.clearance)
        if _locked(board):
            raise ValueError("Close this PCB in KiCad before saving routing defaults.")
        write_atomic_text(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    return path
