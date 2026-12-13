"""@brief In-process PCB editing, inspection and guarded file publication."""

from hashlib import sha256
from pathlib import Path
import tempfile

from .kicad import _digest, _locked, _publish_checked_board, _read_board_path
from .native_document import inspect_board, parse
from .native_edits import apply_native_edit, footprint_request
from .native_preview import airwires_for, render_document
from .project import pcb_project_write
from .routing import _project_snapshot


_UNSET = object()


def _parse_board(raw):
    try:
        document = parse(raw.decode("utf-8"))
    except UnicodeError as error:
        raise ValueError("The PCB document must use UTF-8.") from error
    if document.tag != "kicad_pcb":
        raise ValueError("Select a KiCad PCB document.")
    return document


class NativeDragSnapshot:
    """@brief Evaluate live PCB moves on disposable drafts of one displayed revision.
    @param board_path Local PCB document to read.
    @param revision SHA-256 revision of the displayed PCB.
    """

    def __init__(self, board_path, revision):
        board = _read_board_path(board_path)
        self._raw = board.read_bytes()
        if sha256(self._raw).hexdigest() != revision:
            raise ValueError("The PCB changed after it was displayed. Refresh it and retry.")
        self._project, _ = _project_snapshot(board.with_suffix(".kicad_pro"))
        document = _parse_board(self._raw)
        self._inspection = inspect_board(document)
        self._viewport = self._inspection["info"]
        if document.all("zone"):
            from .native_copper_pour import discard_generated_zone_fills

            if discard_generated_zone_fills(document):
                self._raw = document.dump().encode("utf-8")
                self._inspection = inspect_board(document)

    def render(self, request, layers, *, mirror=False, monochrome=False):
        """@brief Render a valid connected drag pose without modifying the source board.
        @param request Native board edit fields for the current pointer position.
        @param layers Board layers in the displayed plot.
        @param mirror Whether the viewing side is reversed.
        @param monochrome Whether the display uses a black-and-white layer palette.
        @return Connected SVG draft, or None when the footprint has no clean route within the live budget.
        """
        if request.get("action") == "resize" and "image_size" in request:
            key, = request["ids"]
            width, height = request["image_size"]
            design = self._inspection["design"]
            images = [{**image, "width": width, "height": height, "center": request["image_center"]}
                      if image["uuid"] == key else image for image in design.get("images", ())]
            draft = {"info": self._viewport, "design": {**design, "images": images}}
            return render_document(None, draft, layers, mirror=mirror, monochrome=monochrome)
        document = _parse_board(self._raw)
        result = apply_native_edit(document, request, self._project, inspection=self._inspection, route_time_limit=.06)
        if not result.get("pending_routes"):
            draft = inspect_board(document)
            draft["info"] = self._viewport
            return render_document(document, draft, layers, mirror=mirror, monochrome=monochrome)
        return None


class NativeBoardService:
    """@brief Open, update and save PCB files using the local editor and geometry model.
    @param resolve_footprint Optional footprint source resolver for simulation synchronization.
    """

    def __init__(self, *, resolve_footprint=None):
        self._resolve_footprint = resolve_footprint
        self._snapshot = None

    @property
    def footprint_root(self):
        """@brief Return the first available stock footprint directory on disk."""
        from .native_sync import _footprint_roots

        return next((path for path in _footprint_roots() if path.is_dir()), None)

    def inspect_footprints(self, directory, items):
        """@brief Validate electrical pad numbers in local footprint files."""
        from .native_sync import inspect_footprints

        return inspect_footprints(directory, items)

    def _read(self, board_path):
        board = _read_board_path(board_path)
        raw = board.read_bytes()
        revision = sha256(raw).hexdigest()
        if self._snapshot is not None and self._snapshot[:2] == (board, revision):
            return self._snapshot[2:]
        document = _parse_board(raw)
        data = inspect_board(document)
        self._snapshot = board, revision, document, data
        return document, data

    def board_info(self, board_path):
        """@brief Return local geometry, dimensions and simulation-linked IDs."""
        return self._read(board_path)[1]["info"]

    def preview_snapshot(self, board_path):
        """@brief Return placements, edit geometry and layer-aware unrouted guides."""
        _, data = self._read(board_path)
        return data["info"], data["design"], airwires_for(data), "", ""

    def board_airwires(self, board_path):
        """@brief Compute unrouted guides from the local board model."""
        return airwires_for(self._read(board_path)[1])

    def render_svg(self, board_path, layers, *, mirror=False, monochrome=False):
        """@brief Draw the selected PCB layers as a board-scale SVG."""
        document, data = self._read(board_path)
        return render_document(document, data, layers, mirror=mirror, monochrome=monochrome)

    def _write(self, board_path, operation, *, expected_revision=_UNSET, allow_new=False, refresh_pours=False):
        path = Path(board_path).expanduser()
        if path.suffix.lower() != ".kicad_pcb" or path.is_symlink():
            raise ValueError("Choose a native PCB file stored at that location.")
        board = path.resolve()
        if _locked(board):
            raise ValueError("Save and close the PCB in the external editor first.")
        revision = _digest(board)
        if revision is None and not allow_new:
            raise ValueError("The PCB file no longer exists.")
        if expected_revision is not _UNSET and expected_revision != revision:
            raise ValueError("The PCB changed after it was displayed. Refresh it and retry.")
        settings, rules = board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru")
        with pcb_project_write(board, revision, revision_reader=_digest):
            raw = board.read_bytes() if revision is not None else None
            if raw is not None and sha256(raw).hexdigest() != revision:
                raise ValueError("The PCB changed while opening the edit. Refresh and retry.")
            project, settings_revision = _project_snapshot(settings)
            rules_revision = _digest(rules)
            document = _parse_board(raw) if raw is not None else None
            geometry_before = None
            if refresh_pours and document is not None and document.all("zone"):
                from .native_copper_pour import discard_generated_zone_fills

                if discard_generated_zone_fills(document):
                    geometry_before = document.dump()
            draft, result = operation(document, project)
            geometry_after = draft.dump()
            if geometry_before is not None and geometry_after != geometry_before:
                from .native_copper_pour import refill_generated_zones

                refill_generated_zones(draft, project)
                geometry_after = draft.dump()
            updated = raw if geometry_before is not None and geometry_after == geometry_before else geometry_after.encode("utf-8")
            updated_revision = sha256(updated).hexdigest()

            def assert_current():
                if (_locked(board) or _digest(board) != revision or _digest(settings) != settings_revision
                        or _digest(rules) != rules_revision):
                    raise ValueError("The PCB or its rules changed during editing. Refresh and retry.")

            if updated_revision != revision:
                with tempfile.TemporaryDirectory(prefix=".simulab-native-pcb-", dir=board.parent) as directory:
                    staged = Path(directory) / board.name
                    staged.write_bytes(updated)
                    _publish_checked_board(staged, board, assert_current)
                self._snapshot = None
            else:
                assert_current()
            return result, updated_revision

    def _apply_board_edit(self, board_path, request, *, check_drc=True, worker=None, expected_revision=None,
                          include_revision=False):
        def edit(document, project):
            return document, apply_native_edit(document, request, project)

        operation = request["operation"]
        refresh_pours = operation in {"route", "move-track", "edit-track", "delete-track", "unroute-net", "resize",
                                      "edit-objects", "place-footprint"}
        if operation == "edit-footprint":
            refresh_pours = bool({"x", "y", "angle", "side"}.intersection(request["properties"]))
        elif operation == "draw-artwork":
            layer = request.get("layer", "")
            refresh_pours = layer == "Edge.Cuts" or layer.endswith(".Cu")
        result, revision = self._write(board_path, edit, expected_revision=expected_revision if expected_revision is not None else _UNSET,
                                       refresh_pours=refresh_pours)
        return {**result, "revision": revision} if include_revision else result

    def apply_canvas_edit(self, board_path, request, *, expected_revision=None):
        """@brief Save artwork, copper or sheet metadata through the workspace edit transaction.
        @param board_path Native PCB receiving the edit.
        @param request Canvas edit, copper pour, or sheet title block fields.
        @param expected_revision Revision displayed at the time of the canvas edit.
        @return The change details and committed board revision.
        """
        if request.get("operation") not in {"draw-artwork", "copper-pour", "refill-copper", "edit-objects",
                                             "edit-title-block", "place-footprint"}:
            raise ValueError("Choose a supported PCB workspace edit.")
        return self._apply_board_edit(board_path, request, expected_revision=expected_revision, include_revision=True)

    def read_canvas_objects(self, board_path, ids, *, expected_revision=None):
        """@brief Read a portable clipboard snapshot from the displayed board revision."""
        from .native_objects import copy_board_objects

        board = _read_board_path(board_path)
        raw = board.read_bytes()
        if expected_revision is not None and sha256(raw).hexdigest() != expected_revision:
            raise ValueError("The PCB changed after it was displayed. Refresh it and retry.")
        return copy_board_objects(_parse_board(raw), ids)

    def edit_footprint(self, board_path, identity, *, expected_revision=None, include_revision=False, **edits):
        """@brief Save footprint placement or property edits using local PCB geometry checks."""
        request = footprint_request(identity, edits)
        return self._apply_board_edit(board_path, request, expected_revision=expected_revision,
                                       include_revision=include_revision)

    def sync_board(self, board_path, plan, *, expected_revision=_UNSET):
        """@brief Update a PCB from the simulation's physical footprint and named-net plan."""
        from .native_sync import sync_board

        stats, _ = self._write(board_path, lambda document, _project: sync_board(document, plan, resolve=self._resolve_footprint),
                               expected_revision=expected_revision, allow_new=True, refresh_pours=True)
        return stats

    def generate_board(self, board_path, plan, *, expected_revision=_UNSET):
        """@brief Place and locally route a new PCB before publishing the board."""
        from .native_autoroute import route_document
        from .native_sync import sync_board

        def generate(document, project):
            draft, stats = sync_board(document, {**plan, "require_fit": True}, resolve=self._resolve_footprint)
            return draft, (stats, route_document(draft, project))

        result, _ = self._write(board_path, generate, expected_revision=expected_revision, allow_new=True)
        return result

    def route_board(self, board_path, *, expected_revision=_UNSET):
        """@brief Route open copper connections using the native editing geometry."""
        from .native_autoroute import route_document

        result, _ = self._write(board_path, lambda document, project: (document, route_document(document, project)),
                                expected_revision=expected_revision)
        return result

    def run_drc(self, board_path):
        """@brief Return local board design and connectivity findings."""
        from .native_check import check_document

        board = _read_board_path(board_path)
        project, _ = _project_snapshot(board.with_suffix(".kicad_pro"))
        return check_document(self._read(board)[1], project)
