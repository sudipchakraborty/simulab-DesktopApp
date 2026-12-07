"""@brief Persist a bounded, local list of recently used files."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


class RecentFiles:
    """@brief Store recent documents independently of their contents and the UI.
    @param path Local JSON file to read and update.
    @param limit Maximum number of entries, ordered by most recent use.
    """

    def __init__(self, path: str | Path, *, limit: int = 10):
        if limit < 1:
            raise ValueError("The recent files limit must be positive.")
        self._path = Path(path).expanduser().absolute()
        self._limit = limit

    @staticmethod
    def _existing_file(path: Path) -> Path | None:
        try:
            resolved = path.resolve(strict=True)
            return resolved if resolved.is_file() else None
        except (OSError, RuntimeError, ValueError):
            return None

    def paths(self) -> list[Path]:
        """@brief Read the latest saved history without stale or duplicate entries.
        @return Existing files, most recently used first.
        """
        try:
            entries = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return []
        if not isinstance(entries, list):
            return []

        paths = []
        seen = set()
        for entry in entries:
            if not isinstance(entry, str) or not Path(entry).is_absolute():
                continue
            path = self._existing_file(Path(entry))
            if path is None:
                continue
            key = os.path.normcase(str(path))
            if key not in seen:
                seen.add(key)
                paths.append(path)
                if len(paths) == self._limit:
                    break
        return paths

    def record(self, path: str | Path) -> None:
        """@brief Move an existing file to the front and atomically save the list.
        @param path Document used successfully by the host application.
        """
        entry = self._existing_file(Path(path).expanduser())
        if entry is None:
            return
        key = os.path.normcase(str(entry))
        paths = [entry] + [item for item in self.paths() if os.path.normcase(str(item)) != key]
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", dir=self._path.parent,
                prefix=f".{self._path.name}.", suffix=".tmp", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump([str(item) for item in paths[:self._limit]], stream, ensure_ascii=False)
                stream.write("\n")
            os.replace(temporary, self._path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
