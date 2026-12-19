"""@brief Three-way reconciliation of a device's design files with a private Git repository."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

from ..core.local_files import file_write_lock, write_atomic_text
from .git_transport import GitTransport, repository_allowed
from .sync_files import DesignFiles, design_path, validate_design


@dataclass(frozen=True)
class SyncConfig:
    """@brief Device-only connection settings. Git handles authentication."""

    remote: str = ""
    seconds: int = 30
    enabled: bool = False

    @classmethod
    def from_settings(cls, settings: dict) -> SyncConfig:
        """@brief Parse the optional profile section, defaulting to disabled."""
        section = settings.get("dataSync")
        if not isinstance(section, dict):
            return cls()
        remote, seconds = section.get("repository"), section.get("intervalSeconds")
        if type(seconds) is not int or seconds not in (10, 30, *range(60, 3601, 60)):
            seconds = 30
        if not isinstance(remote, str) or not repository_allowed(remote):
            return cls(seconds=seconds)
        return cls(remote, seconds, section.get("enabled") is True)

    def profile(self) -> dict:
        """@return JSON-ready settings without credentials or device inventory."""
        return dict(repository=self.remote, intervalSeconds=self.seconds, enabled=self.enabled)


@dataclass(frozen=True)
class SyncResult:
    """@brief Outcome of one bounded sync pass. Keys never contain device paths."""

    uploaded: tuple[str, ...] = ()
    downloaded: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    pending: tuple[str, ...] = ()
    checked: bool = True

    def summary(self) -> str:
        """@return Short user-facing status for Output and the settings dialog."""
        message = f"Git sync · {len(self.uploaded)} uploaded, {len(self.downloaded)} downloaded."
        if self.conflicts:
            message += f" Review {len(self.conflicts)} file(s) in Sync conflicts."
        if self.pending:
            message += f" Restart to download {len(self.pending)} remote change(s)."
        return message


def _revisions(files):
    return {key: sha256(raw).hexdigest() for key, raw in files.items()}


class DataSync:
    """@brief Synchronize design snapshots without running Git in the user's project tree.
    @param root Device profile for private metadata, Git objects and portable files.
    @param remote Data repository URL, independent of the software update source.
    @param transport Optional injected fetch/publish implementation for other hosts.
    @param files Optional injected snapshot and installation policy.
    """

    def __init__(self, root: Path, remote: str, *, transport=None, files=None):
        self.files = files or DesignFiles(root)
        identity = sha256(remote.encode()).hexdigest()[:24]
        self.directory = root.resolve() / ".sync" / identity
        self.state = self.directory / "revisions.json"
        self.transport = transport or GitTransport(self.directory / "git", remote, timeout=25)

    def _baseline(self) -> dict[str, str]:
        try:
            saved = json.loads(self.state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if (not isinstance(saved, dict) or any(not design_path(key) or not isinstance(value, str)
                or not re.fullmatch("[a-f0-9]{64}", value) for key, value in saved.items())):
            raise ValueError("Invalid local sync history. No designs have been changed.")
        return saved

    def run(self, *, startup=False, force=False) -> SyncResult:
        """@brief Compare local and remote bytes to the last common version.
        @param startup Permit downloads before editors load. Runtime checks never replace open work.
        @param force Contact the server even if the local set is unchanged.
        @return A report of changes committed, restored, preserved or deferred.
        """
        self.directory.mkdir(parents=True, exist_ok=True)
        with file_write_lock(self.state, namespace="sync", conflict_message="Another instance is syncing."):
            base = self._baseline()
            local = self.files.snapshot()
            here = _revisions(local)
            if not (startup or force) and self.state.exists() and here == base:
                return SyncResult(checked=False)
            remote = self.transport.fetch()
            if any(not design_path(key) for key in remote):
                raise ValueError("The data repository contains unsupported design paths.")
            there = _revisions(remote)
            keys = set(base) | set(here) | set(there)
            if len({key.casefold() for key in keys}) != len(keys):
                raise ValueError("Design names differ only in capitalization. Rename one before syncing.")
            if base and not there:
                raise ValueError("Remote data is unexpectedly empty. Kept all local files.")
            for key, revision in here.items():
                if revision != base.get(key):
                    validate_design(key, local[key])
            for key, revision in there.items():
                if revision != base.get(key):
                    validate_design(key, remote[key])

            uploads, downloads, conflicts, pending = {}, [], [], []
            agreed = dict(base)
            for key in sorted(keys):
                old, left, right = base.get(key), here.get(key), there.get(key)
                if left == right:
                    agreed[key] = left
                    continue
                if left is None and self.files.unavailable(key):
                    # A detached drive is not a request to delete a project on every device.
                    pending.append(key)
                    continue
                if right == old:
                    uploads[key] = local.get(key)
                    agreed[key] = left
                    continue

                # Incoming edit. When both sides changed, keep an independent local
                # copy before accepting the remote version during startup.
                conflict = left != old
                if conflict:
                    conflicts.append(key)
                    if left is not None:
                        self.files.preserve(key, local[key], conflict=True)
                    if right is not None:
                        self.files.preserve(key, remote[key], conflict=True)
                if not startup:
                    pending.append(key)
                    continue
                if conflict and right is None:
                    # The last remaining copy was edited here. Restore it to Git.
                    uploads[key] = local[key]
                    agreed[key] = left
                    continue
                self.files.install(key, local.get(key), remote.get(key), conflict=conflict)
                downloads.append(key)
                agreed[key] = right

            if uploads:
                self.transport.publish(uploads)
            # Never acknowledge unpushed work. A lost response is safe to retry,
            # since identical files converge without creating another Git commit.
            agreed = {key: value for key, value in agreed.items() if value is not None}
            if agreed != base or not self.state.exists():
                write_atomic_text(self.state, json.dumps(agreed, indent=2, sort_keys=True))
            return SyncResult(tuple(uploads), tuple(downloads), tuple(conflicts), tuple(pending))
