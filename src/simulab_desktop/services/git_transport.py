"""@brief Transfer a data-only subtree with Git plumbing, without a working checkout."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import math
import os
from pathlib import Path
import re
import signal
import subprocess
from time import monotonic
from uuid import uuid4


MAX_FILES = 8192
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024

_DEVICE = re.compile(r"CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", re.I)
_GITHUB = re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_][A-Za-z0-9._-]*")
_OID = re.compile(rb"[0-9a-f]{40}")


class GitTransportError(RuntimeError):
    """@brief A retryable transfer failure safe to display without Git output or credentials."""


def repository_allowed(remote: str) -> bool:
    """@brief Check the repository syntax locally, without probing network URLs or UNC shares.
    @param remote GitHub HTTPS URL without credentials, or absolute path to a local bare repo.
    @return Whether this is an accepted location. The caller chooses a private repository.
    """
    if not isinstance(remote, str) or not remote.isprintable():
        return False
    if _GITHUB.fullmatch(remote):
        return True
    path = Path(remote)
    if (remote.startswith(("//", "\\\\")) or not path.is_absolute()
            or path.drive.startswith("\\\\") or path.name.casefold() == ".git"):
        return False
    try:
        return ((path / "HEAD").is_file() and (path / "objects").is_dir()
                and (path / "config").is_file() and not (path / ".git").exists())
    except (OSError, ValueError):
        return False


def validate_data_path(name: str) -> None:
    """@brief Require a relative UTF-8 path portable to Windows, including its device rules.
    @param name A slash-separated key relative to the remote data folder.
    """
    if (not isinstance(name, str) or len(name) > 1024 or not name.isprintable()
            or any(char in name for char in '<>:"\\|?*')):
        raise GitTransportError("Invalid data path.")
    for part in name.split("/"):
        if (not part or part.startswith(".") or part.endswith(".") or part.strip() != part
                or _DEVICE.fullmatch(part.partition(".")[0].rstrip()) or len(part.encode()) > 255):
            raise GitTransportError("Invalid data path.")


def _validate_tree(sizes: dict[str, int]) -> None:
    if len(sizes) > MAX_FILES or sum(sizes.values()) > MAX_TOTAL_BYTES:
        raise GitTransportError("Data exceeds the repository file count or size limit.")
    files = {name.casefold() for name in sizes}
    for name, size in sizes.items():
        validate_data_path(name)
        if not 0 <= size <= MAX_FILE_BYTES:
            raise GitTransportError("Data exceeds the per-file size limit.")
        parent = name.casefold()
        while "/" in parent:
            parent = parent.rsplit("/", 1)[0]
            if parent in files:
                raise GitTransportError("Data file and folder paths collide.")
    if len(files) != len(sizes):
        raise GitTransportError("Duplicate data paths on case-insensitive devices.")


class GitTransport:
    """@brief Exchange one snapshot at a time. Serialize users of the same cache."""

    def __init__(self, cache: Path, remote: str, branch: str = "main", *, timeout: float = 20):
        """@param cache Dedicated, initially empty directory for this remote and branch.
        @param remote Credential-free HTTPS GitHub URL or absolute local bare repository.
        @param branch Simple branch name used for fetch and non-forced push.
        @param timeout Wall-clock budget in seconds for each complete transfer.
        """
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}", branch)
                or ".." in branch or branch.endswith((".", ".lock"))):
            raise GitTransportError("Invalid sync branch.")
        if timeout <= 0 or not math.isfinite(timeout):
            raise GitTransportError("Invalid Git timeout.")
        self.timeout = timeout
        self.branch = "refs/heads/" + branch
        self.cache = Path(cache).absolute()
        self.remote = str(remote)
        if not repository_allowed(self.remote):
            raise GitTransportError("Use an HTTPS GitHub address without credentials or a local bare repository.")
        self._protocol = "https" if _GITHUB.fullmatch(self.remote) else "file"
        self._base = ""
        self._snapshot: dict[str, bytes] | None = None

    def _git(self, *args: str, payload: bytes | None = None) -> bytes:
        if monotonic() >= self._deadline:
            raise GitTransportError("Git sync timed out. Retry when connected.")
        # Do not inherit the launching shell's index, repository, hooks or askpass program.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_ALLOW_PROTOCOL=self._protocol, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                   GIT_NO_REPLACE_OBJECTS="1")
        cmd = ["git", "--git-dir=.", "-c", "core.hooksPath=" + os.devnull, "-c", "core.askPass=",
               "-c", "credential.interactive=false", "-c", "http.followRedirects=false", *args]
        try:
            process = subprocess.Popen(
                cmd, cwd=self.cache, env=env, stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            result, _ = process.communicate(payload, timeout=max(0, self._deadline - monotonic()))
        except subprocess.TimeoutExpired:
            # A remote helper can outlive Git and hold the pipe open after a timeout.
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], timeout=2,
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            process.kill()
            process.wait()
            raise GitTransportError("Git sync timed out. Retry when connected.") from None
        except OSError:
            raise GitTransportError("Cannot run Git. Check the Git installation and sync cache.") from None
        if process.returncode:
            if args[0] == "push":
                raise GitTransportError("Git push failed. Check write access or fetch the latest changes and retry.")
            raise GitTransportError(f"Git {args[0]} failed. Check connectivity, repository access and the sync cache.")
        return result

    def _prepare_cache(self) -> None:
        marker = self.cache / "simulab-data-cache"
        identity = sha256(f"{self.remote}\n{self.branch}".encode()).hexdigest()
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            if not any(self.cache.iterdir()):
                with marker.open("x", encoding="ascii") as file:
                    file.write(identity)
            if marker.read_text(encoding="ascii") != identity:
                raise GitTransportError("This sync cache belongs to a different repository.")
            if not (self.cache / "HEAD").is_file():
                self._git("init", "--quiet", "--bare", "--template=", "--initial-branch=main", ".")
        except (OSError, UnicodeError):
            raise GitTransportError("Git needs a dedicated writable sync cache.") from None

    def _read_data(self, commit: str) -> dict[str, bytes]:
        # Check names, modes and uncompressed sizes before requesting any file contents.
        # Ask for the exact advertised commit. Cached Git objects survive app restarts,
        # including commits this device uploaded, without a second network round trip.
        try:
            listing = self._git("ls-tree", "-rlz", commit, "--", "data")
        except GitTransportError:
            self._git("fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules",
                      self.remote, "+" + commit + ":refs/simulab/base")
            listing = self._git("ls-tree", "-rlz", commit, "--", "data")
        objects, sizes = {}, {}
        for row in listing.split(b"\0"):
            if not row:
                continue
            header, path = row.split(b"\t", 1)
            mode, kind, oid, size = header.split()
            if mode != b"100644" or kind != b"blob" or not path.startswith(b"data/") or not size.isdigit():
                raise GitTransportError("Sync accepts only regular data files.")
            try:
                name = path[5:].decode()
            except UnicodeError:
                raise GitTransportError("Remote data names must use UTF-8.") from None
            if name in sizes:
                raise GitTransportError("Duplicate data path.")
            objects[name], sizes[name] = oid, int(size)
        _validate_tree(sizes)
        if not objects:
            return {}
        stream = BytesIO(self._git("cat-file", "--batch", payload=b"\n".join(objects.values()) + b"\n"))
        snapshot = {}
        for name, oid in objects.items():
            if stream.readline() != oid + b" blob %d\n" % sizes[name]:
                raise GitTransportError("Git returned unexpected data.")
            snapshot[name] = stream.read(sizes[name])
            if stream.read(1) != b"\n":
                raise GitTransportError("Incomplete Git data.")
        return snapshot

    def fetch(self) -> dict[str, bytes]:
        """@brief Read the selected branch. Only a successful listing may indicate an empty repository.
        @return Regular files beneath data/, keyed by relative path.
        """
        self._deadline = monotonic() + self.timeout
        previous, snapshot = self._base, self._snapshot
        self._snapshot = None
        self._prepare_cache()
        head = self._git("ls-remote", "--heads", self.remote, self.branch).strip()
        self._base = ""
        if head:
            oid, _, ref = head.partition(b"\t")
            if not _OID.fullmatch(oid) or ref != self.branch.encode():
                raise GitTransportError("Unexpected remote branch information.")
            self._base = oid.decode()
            self._snapshot = (snapshot if previous == self._base and snapshot is not None
                              else self._read_data(self._base))
        else:
            self._snapshot = {}
        return self._snapshot.copy()

    def publish(self, changes: dict[str, bytes | None]) -> bool:
        """@brief Commit incremental edits on the exact fetched parent. Never force a push.
        @param changes Portable keys mapped to replacement bytes, or None to delete.
        @return True if pushed. Fetch again to reconcile after any push failure.
        """
        if self._snapshot is None:
            raise GitTransportError("A successful fetch is required before publishing.")
        self._deadline = monotonic() + self.timeout
        updated = self._snapshot.copy()
        for name, content in changes.items():
            validate_data_path(name)
            if content is None:
                updated.pop(name, None)
            elif isinstance(content, bytes):
                updated[name] = content
            else:
                raise GitTransportError("Data must be bytes or None.")
        if updated == self._snapshot:
            return False
        _validate_tree({name: len(raw) for name, raw in updated.items()})

        # Git fast-import handles binary batches directly. The length-prefixed blobs are
        # opaque, paths exclude controls, and no checkout, clean filters or index are used.
        ref = b"refs/simulab/upload-" + uuid4().hex.encode()
        batch = BytesIO()
        batch.write(b"commit " + ref + b"\nmark :1\ncommitter SimuLab Desktop <simulab@localhost> now\n")
        batch.write(b"data 17\nSync SimuLab data\n")
        if self._base:
            batch.write(b"from " + self._base.encode() + b"\n")
        for name in sorted(self._snapshot.keys() - updated.keys()):
            batch.write(b"D data/" + name.encode() + b"\n")
        for name, content in sorted(updated.items()):
            if content != self._snapshot.get(name):
                batch.write(b"M 100644 inline data/" + name.encode() + b"\ndata %d\n" % len(content))
                batch.write(content)
                batch.write(b"\n")
        batch.write(b"\nget-mark :1\nreset " + ref + b"\n\ndone\n")
        self._snapshot = None
        oid = self._git("fast-import", "--quiet", "--date-format=now", "--done", payload=batch.getvalue()).strip()
        if not _OID.fullmatch(oid):
            raise GitTransportError("Could not create the data commit.")
        self._git("push", "--quiet", "--no-follow-tags", "--recurse-submodules=no",
                  self.remote, oid.decode() + ":" + self.branch)
        self._base = oid.decode()
        self._snapshot = updated
        return True
