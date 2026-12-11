"""@brief File writes shared by the local editors."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import tempfile


@contextmanager
def file_write_lock(path: Path, *, namespace: str, conflict_message: str) -> Iterator[None]:
    """@brief Hold a sibling lock while cooperating processes validate and publish a file.
    @param path Destination in an existing directory.
    @param namespace Stable application name for the lock's purpose.
    @param conflict_message Error shown when another writer holds the lock.
    @return Context holding the OS lock until the file handle closes.
    """
    lock_id = sha256(os.path.normcase(path.name).encode("utf-8")).hexdigest()[:32]
    lock_path = path.parent.resolve() / f".simulab-{namespace}-{lock_id}.lock"
    with lock_path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(conflict_message) from error
        yield


def write_atomic_text(path: str | Path, contents: str) -> None:
    """@brief Atomically replace a local UTF-8 text file using a sibling temporary file.
    @param path Destination file.
    @param contents Complete validated document to publish.
    """
    write_atomic_bytes(path, contents.encode("utf-8"))


def write_atomic_bytes(path: str | Path, contents: bytes, *, before_replace: Callable[[], None] | None = None) -> None:
    """@brief Atomically replace a local binary file using a sibling temporary file.
    @param path Destination file.
    @param contents Complete data to publish.
    @param before_replace Optional validation after staging and immediately before replacement.
    """
    destination = Path(path).expanduser().absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
