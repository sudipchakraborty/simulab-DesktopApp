"""@brief Guarded undo and redo for local PCB edits."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import tempfile

from .kicad import _digest, _locked, _publish_checked_board


def _rules(board: Path) -> tuple[str | None, str | None]:
    return _digest(board.with_suffix(".kicad_pro")), _digest(board.with_suffix(".kicad_dru"))


@dataclass(frozen=True)
class BoardEdit:
    """@brief Exact board snapshots paired with the revisions of their design rules."""

    before: bytes
    after: bytes
    rules: tuple[str | None, str | None]
    label: str

    @property
    def size(self) -> int:
        """@brief Return bytes held by these two snapshots."""
        return len(self.before) + len(self.after)

    def restore(self, board: Path, *, undo: bool) -> None:
        """@brief Replace a board only if the expected board and rule files are current.
        @param board Native PCB file owned by the current workspace.
        @param undo Restore the before snapshot if true, or the after snapshot otherwise.
        """
        expected, target = (self.after, self.before) if undo else (self.before, self.after)
        digest = sha256(expected).hexdigest()
        if _locked(board):
            raise ValueError("Save and close the PCB in KiCad before using undo or redo.")
        if _digest(board) != digest or _rules(board) != self.rules:
            raise ValueError("The board or its design rules changed. Refresh before making more edits.")

        def assert_current():
            if _locked(board) or _digest(board) != digest or _rules(board) != self.rules:
                raise ValueError("The board or its design rules changed during the operation.")

        with tempfile.TemporaryDirectory(prefix=".simulab-history-", dir=board.parent) as directory:
            staged = Path(directory) / board.name
            staged.write_bytes(target)
            _publish_checked_board(staged, board, assert_current)


def record_board_edit(board: Path, revision: str, label: str, operation: Callable):
    """@brief Record one successful edit of the board displayed by the caller.
    @param board Destination of the validated edit operation.
    @param revision Digest of the board shown to the user.
    @param label Short command label for Undo and Redo.
    @param operation Callable that validates and atomically publishes the edit.
    @return The operation result and an optional reversible board change.
    """
    original = board.read_bytes()
    if sha256(original).hexdigest() != revision:
        raise ValueError("The saved board changed. Refresh the layout before editing.")
    rules = _rules(board)
    result = operation()
    updated = board.read_bytes()
    published = result.get("revision") if isinstance(result, dict) else None
    current_rules = _rules(board)
    if published is not None and (sha256(updated).hexdigest() != published or current_rules != rules):
        raise ValueError("The saved board was changed by another editor. Review the refreshed board before editing again.")
    change = BoardEdit(original, updated, rules, label) if original != updated and current_rules == rules else None
    return result, change
