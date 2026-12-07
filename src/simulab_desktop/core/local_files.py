"""@brief File writes shared by the local editors."""

import os
from pathlib import Path
import tempfile


def write_atomic_text(path: str | Path, contents: str) -> None:
    """@brief Atomically replace a local UTF-8 text file using a sibling temporary file.
    @param path Destination file.
    @param contents Complete validated document to publish.
    """
    destination = Path(path).expanduser().absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
