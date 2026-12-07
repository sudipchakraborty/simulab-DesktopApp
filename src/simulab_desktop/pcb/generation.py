"""@brief Transactional local simulation-to-routed-board workflow."""

from pathlib import Path
import os
import shutil
import tempfile

from .kicad import KiCadToolchain, _digest, _locked


def generate_board(toolchain: KiCadToolchain, board_path: str | Path, plan: dict):
    """@brief Synchronize a circuit and route it before publishing the updated board.
    @param toolchain Local KiCad adapter used for placement, routing and design-rule checks.
    @param board_path New or existing destination board.
    @param plan Board parameters, footprint and pad mappings and confirmed removals.
    @return The synchronization counts and local routing result.
    """
    from .autorouting import route_board

    board = Path(board_path).expanduser().resolve()
    if board.suffix.lower() != ".kicad_pcb":
        raise ValueError("A KiCad board must use the .kicad_pcb extension.")
    if _locked(board):
        raise ValueError("The PCB is open in KiCad. Save and close it before generating the board.")
    if not board.exists() and not plan["parts"]:
        raise ValueError("Add at least one board-mounted component or connector before generating a PCB.")

    related = (board, board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru"))
    revisions = {path: _digest(path) for path in related}
    board.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".simulab-generate-", dir=board.parent) as directory:
        staging = Path(directory)
        for path, revision in revisions.items():
            if revision is not None:
                shutil.copyfile(path, staging / path.name)
        staged = staging / board.name
        synchronized = toolchain.sync_board(staged, {**plan, "replace_automatic_routes": True, "require_fit": True})
        routed = route_board(toolchain, staged)
        if routed.unrouted or routed.errors:
            raise ValueError(f"Generation found {routed.unrouted} unrouted connections and "
                             f"{routed.errors} design-rule errors.")
        if _locked(board) or any(_digest(path) != revision for path, revision in revisions.items()):
            raise ValueError("The PCB or its rules changed in another editor. Reopen the project and try again.")
        if _digest(staged) != revisions[board]:
            os.replace(staged, board)
    return synchronized, routed
