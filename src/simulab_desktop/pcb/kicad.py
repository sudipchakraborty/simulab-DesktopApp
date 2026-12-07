"""@brief Local KiCad toolchain bridge. KiCad owns board geometry, checks and plots."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from time import sleep
from uuid import UUID
from xml.etree import ElementTree

from ..footprints import export_kicad_footprint, load_footprint
from ..footprints.catalog import footprint_catalog
from .airwires import connection_guides


_WORKER = Path(__file__).with_name("kicad_worker.py")
_NO_CONSOLE = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
_NATIVE_FOOTPRINT = ".simulab-footprint.json"
_LIBRARY_ID = re.compile(r"([\w.+-]+):([\w.+()\- ]+)", re.ASCII)
_LAYER = re.compile(r"[A-Za-z0-9_.-]+")
_SVG_LENGTH = re.compile(r"([0-9]+(?:\.[0-9]+)?)mm")


def _execute(args: list[str | Path], *, payload: str | None = None, timeout: int = 120):
    # Use files for finite KiCad jobs. On Windows a concurrent child process
    # can inherit a pipe writer and prevent communicate() from seeing EOF.
    try:
        text_file = {"mode": "w+t", "encoding": "utf-8", "errors": "replace"}
        with (tempfile.TemporaryFile(**text_file) as stdin, tempfile.TemporaryFile(**text_file) as stdout,
              tempfile.TemporaryFile(**text_file) as stderr):
            if payload is not None:
                stdin.write(payload)
                stdin.seek(0)
            result = subprocess.run(
                [str(value) for value in args], stdin=stdin, stdout=stdout, stderr=stderr,
                timeout=timeout, creationflags=_NO_CONSOLE,
            )
            stdout.seek(0)
            output = stdout.read()
            stderr.seek(0)
            diagnostic = stderr.read()
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"KiCad did not finish within {timeout} seconds.") from error
    if result.returncode:
        detail = diagnostic.strip() or output.strip() or f"Exit code {result.returncode}."
        raise ValueError(f"KiCad {Path(args[0]).stem}: {detail[-4000:]}")
    return output


def _digest(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def _locked(board: Path) -> bool:
    return board.with_name(f"~{board.name}.lck").exists()


def _publish_checked_board(staged: Path, board: Path, assert_current: Callable[[], None]) -> None:
    """@brief Replace a verified board and recheck its revision on a Windows sharing retry.
    @param staged Complete native board ready to publish on the same filesystem.
    @param board Original board to replace atomically.
    @param assert_current Callback that checks the board and its rules for concurrent changes.
    """
    for pause in (.04, .08, .16, .32, None):
        assert_current()
        try:
            os.replace(staged, board)
            return
        except PermissionError as error:
            if pause is None or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            sleep(pause)


def _read_board_path(path: str | Path) -> Path:
    board = Path(path).expanduser().resolve()
    if board.suffix.lower() != ".kicad_pcb" or not board.is_file():
        raise ValueError(f"Select an existing KiCad board file: {board.name}")
    return board


def _placement_number(value) -> bool:
    return type(value) in (int, float) and abs(value) <= 2000 and math.isfinite(value)


def _stage_footprint(path: str | Path, library: Path) -> Path:
    source = Path(path).expanduser().resolve()
    if source.suffix.lower() != ".kicad_mod" or not source.is_file():
        raise ValueError(f"Select an existing KiCad footprint file: {source.name}")
    library.mkdir()
    staged = library / f"{source.stem}.kicad_mod"
    shutil.copyfile(source, staged)
    return staged


def _footprint_root(bin_dir: Path) -> Path | None:
    candidates = [
        Path(os.environ["KICAD10_FOOTPRINT_DIR"]) if os.environ.get("KICAD10_FOOTPRINT_DIR") else None,
        bin_dir.parent / "share" / "kicad" / "footprints",
        Path("/usr/share/kicad/footprints"),
    ]
    return next((path for path in candidates if path is not None and path.is_dir()), None)


def _padded_board_svg(data: bytes) -> bytes:
    """Keep the complete outline in the plot after KiCad rounds the page dimensions."""
    try:
        root = ElementTree.fromstring(data)
        lengths = [_SVG_LENGTH.fullmatch(root.attrib[key]) for key in ("width", "height")]
        x, y, view_width, view_height = map(float, root.attrib["viewBox"].split())
        width, height = (float(length[1]) for length in lengths if length is not None)
        if any(not math.isfinite(value) for value in (x, y, view_width, view_height)) or min(
            width, height, view_width, view_height
        ) <= 0:
            raise ValueError
    except (ElementTree.ParseError, KeyError, ValueError) as error:
        raise ValueError("KiCad returned an SVG without usable millimeter dimensions.") from error
    pad = 0.5
    pad_x, pad_y = pad * view_width / width, pad * view_height / height
    values = {
        b"width": f"{width + 2 * pad:.10g}mm",
        b"height": f"{height + 2 * pad:.10g}mm",
        b"viewBox": " ".join(f"{value:.10g}" for value in (
            x - pad_x, y - pad_y, view_width + 2 * pad_x, view_height + 2 * pad_y,
        )),
    }

    def pad_root(match):
        tag = match[0]
        for key, value in values.items():
            tag = re.sub(rb"\b" + key + rb'\s*=\s*"[^"]*"', key + b'="' + value.encode("ascii") + b'"', tag, count=1)
        return tag

    return re.sub(rb"<svg\b[^>]*>", pad_root, data, count=1)


@dataclass(frozen=True)
class BoardAirwires:
    """@brief Unrouted KiCad connections and SVG plot origin, in board millimeters."""

    plot_origin: tuple[float, float]
    connections: tuple[tuple[tuple[float, float], tuple[float, float]], ...]


@dataclass(frozen=True)
class KiCadToolchain:
    """@brief Local KiCad executables and optional stock footprint library.

    @param cli Installed kicad-cli binary.
    @param editor Installed graphical PCB Editor.
    @param python Interpreter able to import this KiCad release's pcbnew bindings.
    @param footprint_root Directory of installed stock .pretty libraries.
    """

    cli: Path
    editor: Path
    python: Path
    footprint_root: Path | None = None
    _edit_baselines: dict = field(default_factory=dict, init=False, compare=False, repr=False)

    @classmethod
    def discover(cls, bin_directory: str | Path | None = None) -> KiCadToolchain:
        """@brief Find KiCad 10 and its local board bindings.

        @param bin_directory Optional explicit binary directory. SIMULAB_KICAD_BIN can also select it.
        @return A toolchain ready to read, write and plot real KiCad boards.
        """
        supplied = bin_directory or os.environ.get("SIMULAB_KICAD_BIN")
        exe = ".exe" if os.name == "nt" else ""
        if supplied:
            directories = [Path(supplied).expanduser()]
        else:
            directories = []
            found_cli = shutil.which("kicad-cli")
            if found_cli:
                directories.append(Path(found_cli).resolve().parent)
            if os.name == "nt":
                install = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad"
                directories.extend(path / "bin" for path in sorted(install.glob("10*"), reverse=True))
        for directory in dict.fromkeys(directories):
            cli = directory / f"kicad-cli{exe}"
            editor = directory / f"pcbnew{exe}"
            if not cli.is_file() or not editor.is_file():
                continue
            interpreters = [directory / f"python{exe}"]
            if os.name != "nt":
                interpreters.extend((directory / "python3", Path("/usr/bin/python3"), Path(sys.executable)))
            try:
                version = _execute([cli, "version"], timeout=10).strip()
            except (ValueError, OSError):
                continue
            if not re.match(r"^10\.", version):
                continue
            for interpreter in dict.fromkeys(interpreters):
                if not interpreter.is_file():
                    continue
                try:
                    installed = _execute(
                        [interpreter, "-c", "import pcbnew; print(pcbnew.GetBuildVersion())"],
                        timeout=15,
                    ).strip()
                except (ValueError, OSError):
                    continue
                if re.match(r"^10\.", installed):
                    return cls(cli.resolve(), editor.resolve(), interpreter.resolve(), _footprint_root(directory))
        raise FileNotFoundError(
            "KiCad 10 with PCB Editor, kicad-cli and its Python board bindings is required. "
            "Set SIMULAB_KICAD_BIN to the KiCad binary directory if it is installed in a custom location."
        )

    def _board_worker(self, request: dict, *, worker: Path | None = None) -> dict:
        script = _WORKER if worker is None else worker
        if not script.is_file():
            raise ValueError("The packaged KiCad board worker was not found.")
        # Native pcbnew can write diagnostics directly to stdout, even on success.
        with tempfile.TemporaryDirectory(prefix="simulab-kicad-response-") as temporary:
            response = Path(temporary) / "response.json"
            payload = json.dumps({**request, "response": str(response)}, ensure_ascii=True)
            _execute([self.python, "-X", "utf8", script], payload=payload)
            try:
                result = json.loads(response.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise ValueError("KiCad returned an invalid board response.") from error
            if not isinstance(result, dict):
                raise ValueError("KiCad returned an invalid board response.")
            return result

    def inspect_footprints(self, directory: Path, items: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
        """@brief Validate a batch of native library footprints with the installed KiCad.

        @param directory Staged KiCad .pretty folder to read.
        @param items Footprint filename stems selected for import.
        @return Numbered electrical pads by footprint name. Empty tuples describe pinless parts.
        """
        result = self._board_worker({"operation": "inspect-footprints", "directory": str(directory), "items": items})
        if result.keys() != set(items) or any(
            not isinstance(pads, list) or any(not isinstance(pad, str) or not pad for pad in pads)
            for pads in result.values()
        ):
            raise ValueError("KiCad returned invalid footprint pad numbers.")
        return {item: tuple(pads) for item, pads in result.items()}

    def footprint_path(self, source: str) -> Path:
        """@brief Resolve an installed library ID or explicit footprint file.

        @param source Catalog identifier or a local footprint path.
        @return The physical native or KiCad footprint file.
        """
        if source.startswith("SimuLabCatalog:"):
            entry = footprint_catalog().get(source.partition(":")[2])
            native = entry.native_path() if entry else None
            if native is None:
                raise ValueError(f"Unknown native catalog footprint: {source}")
            source = str(native)
        stock = _LIBRARY_ID.fullmatch(source)
        if stock:
            library, item = stock.groups()
            if library in (".", "..") or item in (".", "..") or self.footprint_root is None:
                raise ValueError(f"The installed KiCad footprint library is required for {source}.")
            path = self.footprint_root / f"{library}.pretty" / f"{item}.kicad_mod"
        else:
            path = Path(source).expanduser()
            if not path.name.lower().endswith((_NATIVE_FOOTPRINT, ".kicad_mod")):
                raise ValueError(f"Footprint file not found: {source}")
        if not path.is_file():
            raise ValueError(f"KiCad footprint not found: {source}")
        return path.resolve()

    def preview_footprint(self, path: str | Path) -> dict:
        """@brief Plot and inspect an actual local KiCad footprint.

        @param path Native KiCad footprint file to read.
        @return SVG, verified electrical pad numbers, editable geometry and source digest.
        """
        with tempfile.TemporaryDirectory(prefix="simulab-footprint-preview-") as directory:
            workspace = Path(directory)
            staged = _stage_footprint(path, workspace / "input.pretty")
            metadata = self._board_worker({
                "operation": "footprint-geometry", "directory": str(staged.parent), "item": staged.stem,
            })
            plot_dir = workspace / "plot"
            plot_dir.mkdir()
            _execute([self.cli, "fp", "export", "svg", "--output", plot_dir,
                      "--layers", "F.Cu,B.Cu,F.Fab,B.Fab,F.SilkS,B.SilkS,Edge.Cuts",
                      "--sketch-pads-on-fab-layers", "--footprint", staged.stem, staged.parent])
            plot = plot_dir / f"{staged.stem}.svg"
            if not plot.is_file() or not plot.stat().st_size:
                raise ValueError("KiCad did not produce a footprint preview.")
            return {**metadata, "svg": plot.read_bytes(), "digest": _digest(staged)}

    def save_footprint_copy(
        self, source: str | Path, destination: str | Path, pads: tuple[dict, ...], *,
        added_pads: tuple[dict, ...] = (), removed_pads: tuple[dict, ...] = (),
        expected_digest: str | None = None,
    ) -> Path:
        """@brief Edit selected pads using native KiCad and publish a separate footprint.

        @param source Original KiCad footprint file.
        @param destination New KiCad filename, leaving the original untouched.
        @param pads Expected pad identities and their edited geometry in millimetres.
        @param added_pads New standard pad geometries.
        @param removed_pads Expected identities of existing editable pads to remove.
        @param expected_digest Optional hash from the preview for optimistic source validation.
        @return The new absolute KiCad footprint path.
        """
        target = Path(destination).expanduser().absolute()
        if (target.suffix.lower() != ".kicad_mod" or not target.stem or target.stem in (".", "..")
                or target.stem != target.stem.strip() or not target.stem.isprintable()
                or any(character in '<>:"/\\|?*' for character in target.stem)):
            raise ValueError("Choose a valid new .kicad_mod filename.")
        if target.exists():
            raise FileExistsError(f"Footprint already exists: {target}")
        with tempfile.TemporaryDirectory(prefix="simulab-footprint-edit-") as directory:
            workspace = Path(directory)
            original = _stage_footprint(source, workspace / "input.pretty")
            if expected_digest is not None and _digest(original) != expected_digest:
                raise ValueError("The KiCad footprint source changed. Reload it before saving.")
            output = workspace / "output.pretty"
            output.mkdir()
            self._board_worker({
                "operation": "save-footprint-copy", "directory": str(original.parent),
                "item": original.stem, "destination": str(output), "name": target.stem, "pads": pads,
                "added_pads": added_pads, "removed_pads": removed_pads,
            })
            staged = output / f"{target.stem}.kicad_mod"
            if not staged.is_file() or not staged.stat().st_size:
                raise ValueError("KiCad did not save the edited footprint.")
            target.parent.mkdir(parents=True, exist_ok=True)
            created = False
            try:
                with staged.open("rb") as original_copy, target.open("xb") as new_file:
                    created = True
                    shutil.copyfileobj(original_copy, new_file)
            except OSError:
                if created:
                    target.unlink(missing_ok=True)
                raise
        return target

    def _resolve_footprint(self, source: str, workspace: Path) -> dict:
        path = self.footprint_path(source)
        stock = _LIBRARY_ID.fullmatch(source)
        nickname = stock[1] if stock and not source.startswith("SimuLabCatalog:") else "SimuLab"
        if path.name.lower().endswith(_NATIVE_FOOTPRINT):
            footprint = load_footprint(path)
            path = workspace / f"{len(list(workspace.glob('*.pretty')))}.pretty" / f"{footprint.name}.kicad_mod"
            export_kicad_footprint(path, footprint)
        elif not stock:
            path = _stage_footprint(path, workspace / f"{len(list(workspace.glob('*.pretty')))}.pretty")
        digest = _digest(path)
        if digest is None:
            raise ValueError(f"KiCad footprint not found: {source}")
        return {"directory": str(path.parent), "item": path.stem, "nickname": nickname, "digest": digest}

    def sync_board(self, board_path: str | Path, plan: dict) -> dict:
        """@brief Stage a PCB update and publish it only after KiCad accepts the full plan.

        @param board_path Destination .kicad_pcb file.
        @param plan Resolved simulation parts, pad nets and initial outline in millimeters.
        @return Counts for added, updated and removed footprints with any warnings.
        """
        board = Path(board_path).expanduser().resolve()
        if board.suffix.lower() != ".kicad_pcb":
            raise ValueError("A KiCad board must use the .kicad_pcb extension.")
        if _locked(board):
            raise ValueError("The PCB is open in KiCad. Save and close it there before updating the board.")
        board.parent.mkdir(parents=True, exist_ok=True)
        original = _digest(board)
        with tempfile.TemporaryDirectory(prefix=".simulab-pcb-", dir=board.parent) as temporary:
            workspace = Path(temporary)
            staged = workspace / board.name
            resolved = {}
            parts = []
            for part in plan["parts"]:
                source = part["footprint"]
                if source not in resolved:
                    try:
                        resolved[source] = self._resolve_footprint(source, workspace)
                    except (ValueError, OSError) as error:
                        raise ValueError(f"{part['label']}: {error}") from error
                parts.append({**part, "library": resolved[source]})
            result = self._board_worker({
                "operation": "sync", "input": str(board) if original else "", "output": str(staged),
                "plan": {**plan, "parts": parts},
            })
            if _locked(board) or _digest(board) != original:
                raise ValueError("The board changed in another editor. Save and close it there before retrying.")
            if not staged.is_file() or not staged.stat().st_size:
                raise ValueError("KiCad did not produce a board.")
            if original is None or any(result[key] for key in ("added", "updated", "removed")):
                os.replace(staged, board)
            return result

    def board_info(self, board_path: str | Path) -> dict:
        """@brief Return real outline dimensions, enabled layers, footprint count and managed IDs."""
        return self._board_worker({"operation": "info", "input": str(_read_board_path(board_path))})

    def preview_snapshot(self, board_path: str | Path) -> tuple[dict, dict, BoardAirwires | None, str, str]:
        """@brief Load editor geometry, pad and track data, and airwires from one KiCad board load.
        @param board_path Existing native board shown by the editor.
        @return Board info, edit geometry, connections, and optional edit/connection diagnostics.
        """
        board = _read_board_path(board_path)
        data = self._board_worker({"operation": "preview-snapshot", "input": str(board)})
        airwires, wire_error = None, data["airwire_error"]
        if data["airwires"] is not None:
            try:
                airwires = self._read_airwires(board, data["airwires"])
            except (OSError, ValueError) as error:
                wire_error = str(error)
        return data["info"], data["design"], airwires, data["design_error"], wire_error

    def move_footprint(self, board_path: str | Path, reference: str, *, x: float, y: float, angle: float) -> bool:
        """@brief Publish a checked placement change to an existing PCB.
        @param board_path Native KiCad board to update.
        @param reference Unique footprint reference shown in the placement list.
        @param x Absolute KiCad X position in millimeters.
        @param y Absolute KiCad Y position in millimeters.
        @param angle Rotation angle in degrees.
        @return Whether the staged position differed from the saved position.
        """
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("Choose a footprint to move.")
        if not all(_placement_number(value) for value in (x, y, angle)):
            raise ValueError("Enter finite board coordinates and rotation.")
        result = self._apply_board_edit(board_path, {
            "operation": "move-footprint", "reference": reference, "x": x, "y": y, "angle": angle % 360,
        })
        return result["changed"]

    def edit_footprint(
        self, board_path: str | Path, footprint_id: str, *,
        x: float | None = None, y: float | None = None, angle: float | None = None,
        side: str | None = None, locked: bool | None = None, reference: str | None = None,
        value: str | None = None, expected_revision: str | None = None, include_revision: bool = False,
    ) -> dict:
        """@brief Edit a footprint by its KiCad identity and publish a checked native board.
        @param board_path Existing KiCad PCB.
        @param footprint_id KiCad footprint UUID from board_info.
        @param x Optional absolute X coordinate in millimeters.
        @param y Optional absolute Y coordinate in millimeters.
        @param angle Optional absolute orientation in degrees.
        @param side Optional populated side, front or back.
        @param locked Optional board-space placement lock state.
        @param reference Optional unique PCB reference.
        @param value Optional displayed footprint value.
        @param expected_revision Optional SHA-256 of the PCB shown to the caller.
        @param include_revision Return the exact published revision for a subsequent queued edit.
        @return A change flag and the count of affected generated copper items cleared for rerouting.
        """
        try:
            footprint_id = str(UUID(footprint_id))
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("Choose a valid placed footprint.") from error
        if any(item is not None and not _placement_number(item) for item in (x, y, angle)):
            raise ValueError("Enter finite board coordinates and rotation.")
        if side is not None and side not in ("front", "back"):
            raise ValueError("Choose the front or back side.")
        if locked is not None and type(locked) is not bool:
            raise ValueError("Choose whether the footprint is locked.")
        if reference is not None and (not isinstance(reference, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_+./-]{0,79}", reference,
        )):
            raise ValueError("Enter a valid PCB reference, such as R1 or J2.")
        if value is not None and (not isinstance(value, str) or len(value) > 400 or (value and not value.isprintable())):
            raise ValueError("Enter a footprint value on one line.")
        properties = {key: item for key, item in (
            ("x", x), ("y", y), ("angle", angle % 360 if angle is not None else None), ("side", side),
            ("locked", locked), ("reference", reference), ("value", value),
        ) if item is not None}
        return self._apply_board_edit(
            board_path, {"operation": "edit-footprint", "uuid": footprint_id, "properties": properties},
            check_drc=bool(properties.keys() - {"locked"}), expected_revision=expected_revision,
            include_revision=include_revision,
        )

    def _apply_board_edit(
        self, board_path: str | Path, request: dict, *, check_drc: bool = True,
        worker: Path | None = None, expected_revision: str | None = None, include_revision: bool = False,
    ) -> dict:
        """@brief Run a standalone PCB edit against a staged copy before publishing.
        @param board_path Existing native board to edit.
        @param request Worker operation and editable parameters.
        @param check_drc Whether to guard the edit against new design rule violations.
        @param worker Optional standalone KiCad Python operation script.
        @param expected_revision Optional digest read when selecting an object from the board.
        @param include_revision Include the published board SHA-256 in the result.
        @return Worker result with changed state and any edit details.
        """
        from .autorouting import _significant

        board = _read_board_path(board_path)
        if _locked(board):
            raise ValueError("Save and close the PCB in KiCad before editing it here.")
        revisions = {path: _digest(path) for path in (
            board, board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru"),
        )}
        if expected_revision is not None and revisions[board] != expected_revision:
            raise ValueError("The PCB changed after it was displayed. Refresh it and retry.")
        with tempfile.TemporaryDirectory(prefix=".simulab-edit-", dir=board.parent) as directory:
            work = Path(directory)
            for path, revision in revisions.items():
                if revision is not None:
                    staged = work / path.name
                    shutil.copyfile(path, staged)
                    if _digest(staged) != revision:
                        raise ValueError("The PCB or its rules changed while staging the edit. Refresh and retry.")
            original = work / board.name
            candidate = work / "edit" / board.name
            candidate.parent.mkdir()
            result = self._board_worker({**request, "input": str(original), "output": str(candidate)}, worker=worker)
            if not result["changed"]:
                return result
            if not candidate.is_file() or not candidate.stat().st_size:
                raise ValueError("KiCad did not produce a board.")
            if check_drc:
                for path, revision in revisions.items():
                    if path != board and revision is not None:
                        shutil.copyfile(work / path.name, candidate.parent / path.name)
                rules = tuple(digest for path, digest in revisions.items() if path != board)
                before_key = (board, revisions[board], *rules)
                # The last accepted candidate is the next edit's baseline when the files still match.
                before = self._edit_baselines.get(before_key)
                if before is None:
                    before = _significant(self.run_drc(original)["violations"])
                    self._edit_baselines.clear()
                    self._edit_baselines[before_key] = before
                after = _significant(self.run_drc(candidate)["violations"])
                added = after - before
                if added:
                    message = next(iter(added))[1]
                    raise ValueError(f"KiCad rejected the PCB edit: {message}")
            def assert_current():
                if _locked(board) or any(_digest(path) != revision for path, revision in revisions.items()):
                    raise ValueError("The PCB or its rules changed during editing. Reopen the board and retry.")

            candidate_revision = _digest(candidate) if check_drc or include_revision else None
            _publish_checked_board(candidate, board, assert_current)
            if check_drc:
                self._edit_baselines.clear()
                self._edit_baselines[(board, candidate_revision, *rules)] = after
            if include_revision:
                result["revision"] = candidate_revision
        return result

    def board_airwires(self, board_path: str | Path) -> BoardAirwires:
        """@brief Compute routing guides from the saved KiCad pad and copper connectivity.
        @param board_path Saved KiCad board; files are opened read-only.
        @return Connection endpoints and the plot's board-space origin, in millimeters.
        """
        board = _read_board_path(board_path)
        data = self._board_worker({"operation": "airwires", "input": str(board)})
        return self._read_airwires(board, data)

    def _read_airwires(self, board, data):
        origin_x, origin_y = data["plot_origin"]
        connections = [segment for groups in data["net_groups"] for segment in connection_guides(groups)]
        if len(connections) != data["unconnected_count"]:
            # Disconnected copper can lack a pad anchor. Ask KiCad for those cases.
            connections.clear()
            report = self._read_drc(board, ["--severity-all"])
            for violation in report.get("unconnected_items", ()):
                if violation.get("type") != "unconnected_items":
                    continue
                items = violation.get("items", ())
                if len(items) != 2:
                    continue
                points = tuple((item.get("pos", {}).get("x"), item.get("pos", {}).get("y")) for item in items)
                if all(type(value) in (int, float) and math.isfinite(value) for point in points for value in point):
                    connections.append(points)
            if not connections:
                raise ValueError("KiCad found unrouted items but returned no connection coordinates.")
        return BoardAirwires((origin_x, origin_y), tuple(connections))

    def render_svg(
        self, board_path: str | Path, layers: tuple[str, ...], *, mirror: bool = False, monochrome: bool = False,
    ) -> bytes:
        """@brief Plot the selected real copper, legend and outline layers at board scale.

        @param board_path Saved KiCad board.
        @param layers Standard KiCad plot layer names.
        @param mirror Mirror the plot across the vertical axis.
        @param monochrome Use KiCad's black-and-white plot setting.
        @return Single vector SVG with physical dimensions in millimeters.
        """
        board = _read_board_path(board_path)
        if not layers or any(not _LAYER.fullmatch(layer) for layer in layers):
            raise ValueError("Select at least one valid KiCad plot layer.")
        with tempfile.TemporaryDirectory(prefix="simulab-plot-") as temporary:
            output = Path(temporary) / "board.svg"
            options = ["--mirror"] if mirror else []
            if monochrome:
                options.append("--black-and-white")
            _execute([self.cli, "pcb", "export", "svg", "--mode-single", "--page-size-mode", "2",
                      "--exclude-drawing-sheet", "--layers", ",".join(layers), "--output", output, *options, board])
            if not output.is_file() or not output.stat().st_size:
                raise ValueError("KiCad did not produce an SVG plot.")
            return _padded_board_svg(output.read_bytes())

    def run_drc(self, board_path: str | Path) -> dict:
        """@brief Run KiCad Design Rules Checker and return its JSON report."""
        return self._read_drc(_read_board_path(board_path), ["--refill-zones"])

    def _read_drc(self, board: Path, options: list[str]) -> dict:
        with tempfile.TemporaryDirectory(prefix="simulab-drc-") as temporary:
            output = Path(temporary) / "drc.json"
            _execute([self.cli, "pcb", "drc", "--format", "json", "--units", "mm", *options,
                      "--output", output, board])
            if not output.is_file():
                raise ValueError("KiCad did not produce a design-rule report.")
            try:
                return json.loads(output.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError as error:
                raise ValueError("KiCad returned an invalid design-rule report.") from error

    def export_fabrication(self, board_path: str | Path, directory: str | Path) -> Path:
        """@brief Stage common fabrication layers and Excellon drill files.

        @param board_path Saved KiCad board.
        @param directory New output directory or an existing folder for a new fabrication subfolder.
        @return Populated directory, published without overwriting older exports.
        """
        board = _read_board_path(board_path)
        original = _digest(board)
        target = Path(directory).expanduser().resolve()
        if target.is_dir():
            parent = target
            stem = f"{board.stem}-fabrication"
            target = parent / stem
            index = 2
            while target.exists():
                target = parent / f"{stem}-{index}"
                index += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".simulab-fab-", dir=target.parent) as temporary:
            staging = Path(temporary) / "fabrication"
            staging.mkdir()
            info = self.board_info(board)
            common = ("F.Mask", "B.Mask", "F.Silkscreen", "B.Silkscreen", "F.Paste", "B.Paste", "Edge.Cuts")
            layers = [*info["copper_layers"], *(layer for layer in common if layer in info["layers"])]
            _execute([self.cli, "pcb", "export", "gerbers", "--layers", ",".join(layers), "--check-zones", "--no-protel-ext",
                      "--output", staging, board])
            _execute([self.cli, "pcb", "export", "drill", "--format", "excellon", "--output", staging, board])
            if sum(path.suffix == ".gbr" and path.stat().st_size > 0 for path in staging.iterdir()) < len(layers):
                raise ValueError("KiCad did not produce every selected Gerber layer.")
            if not any(path.suffix == ".drl" and path.stat().st_size for path in staging.iterdir()):
                raise ValueError("KiCad did not produce drill data.")
            if _digest(board) != original:
                raise ValueError("The board changed during fabrication export. Save it and retry the export.")
            if target.exists():
                raise ValueError("The fabrication output directory was created by another process.")
            os.rename(staging, target)
        return target

    def open_editor(self, board_path: str | Path) -> subprocess.Popen:
        """@brief Open the actual KiCad PCB Editor for full board placement and routing."""
        board = _read_board_path(board_path)
        return subprocess.Popen([str(self.editor), str(board)], cwd=board.parent)
