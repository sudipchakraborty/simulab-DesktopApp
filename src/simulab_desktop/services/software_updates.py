"""@brief Check and install a versioned Desktop release from its fixed code repository."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from uuid import uuid4

from .. import __version__


# Neither the profile nor the synchronized data repository selects executable code.
DESKTOP_REPOSITORY = "https://github.com/sudipchakraborty/simulab-DesktopApp.git"
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UpdateError(RuntimeError):
    """@brief An actionable update failure safe to display without command output."""


@dataclass(frozen=True)
class Release:
    """@brief Version and exact upstream commit displayed for a user's approval."""

    version: str
    commit: str


def _version(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2}", value):
        raise UpdateError("The release does not specify a stable X.Y.Z version.")
    return tuple(map(int, value.split(".")))


def _run(directory: Path, command: list[str], message: str, timeout=25) -> str:
    # Keep credentials, private URLs and raw Git/Pip diagnostics out of the log.
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    environment.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                       GIT_NO_REPLACE_OBJECTS="1", PIP_NO_INPUT="1")
    # Inherit saved credentials but neither interactive prompts nor hooks, including Git run by pip.
    options = {"core.hooksPath": os.devnull, "core.askPass": "",
               "credential.interactive": "false", "http.followRedirects": "false"}
    environment["GIT_CONFIG_COUNT"] = str(len(options))
    for index, (key, value) in enumerate(options.items()):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    try:
        result = subprocess.run(command, cwd=directory, env=environment, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout, check=True, creationflags=_HIDDEN)
        return result.stdout.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise UpdateError(message) from error


def _git(directory: Path, *args: str, message="Check Git, your connection and Desktop repository access.") -> str:
    return _run(directory, ["git", *args], message)


def _executable(root: Path) -> Path:
    return root / "dist" / "SimuLabDesktop" / "SimuLabDesktop.exe"


def _build_python(root: Path) -> Path:
    return root / ".venv" / "Scripts" / "python.exe"


def _rebuild(root: Path) -> None:
    # The stock builder replaces its entire output directory. Preserve the old folder
    # first, and put it back on any packaging error, including an incomplete build.
    executable = _executable(root)
    if executable.resolve() != executable or not executable.is_file():
        raise UpdateError("Cannot safely identify the original Desktop build folder.")
    folder = executable.parent
    suffix = uuid4().hex[:12]
    backup = folder.with_name(f"SimuLabDesktop-previous-{suffix}")
    folder.rename(backup)
    try:
        _run(root, ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(root / "Build-Desktop.ps1")],
             "Desktop build failed. Check the build requirements and run Build-Desktop.ps1.", timeout=1800)
        if not executable.is_file() or not (folder / "_internal").is_dir():
            raise UpdateError("The new Desktop folder is incomplete.")
    except (OSError, UpdateError):
        if folder.exists():
            folder.rename(folder.with_name(f"SimuLabDesktop-incomplete-{suffix}"))
        backup.rename(folder)
        raise


@dataclass(frozen=True)
class SoftwareUpdates:
    """@brief Read upstream metadata without importing or executing downloaded source.
    @param profile Device-local directory for the decision history.
    @param checkout Source repository for an editable install, or None for a wheel.
    @param current Running application's version.
    @param repository Trusted upstream supplied by the host, never from a project file.
    @param frozen Whether a PyInstaller folder must be rebuilt after updating source.
    """

    profile: Path
    checkout: Path | None
    current: str = __version__
    repository: str = DESKTOP_REPOSITORY
    frozen: bool = False

    @classmethod
    def desktop(cls, profile: Path) -> SoftwareUpdates:
        """@brief Resolve the installation from the running module, independent of the current directory."""
        if getattr(sys, "frozen", False):
            executable = Path(sys.executable).resolve()
            root = executable.parent.parent.parent
            supported = (executable == _executable(root) and (root / ".git").exists()
                         and (root / "Build-Desktop.ps1").is_file() and _build_python(root).is_file())
            return cls(profile, root if supported else None, frozen=True)
        parent = Path(__file__).resolve().parents[2]
        return cls(profile, parent.parent if parent.name == "src" else None)

    def record(self, release: Release, decision: str, message: str = "") -> None:
        """@brief Append a UTC-stamped choice or install outcome to the device-local history."""
        folder = self.profile / "updates"
        folder.mkdir(parents=True, exist_ok=True)
        entry = dict(time=datetime.now(timezone.utc).isoformat(), current=self.current,
                     version=release.version, commit=release.commit, decision=decision, message=message)
        with (folder / "history.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")

    def _read_release(self, directory: Path, commit: str) -> Release | None:
        try:
            manifest = tomllib.loads(_git(directory, "show", f"{commit}:pyproject.toml"))["project"]
            version = manifest["version"]
            if manifest["name"] != "simulab-desktop":
                raise UpdateError("The upstream package is not SimuLab Desktop.")
        except (ValueError, KeyError, TypeError) as error:
            raise UpdateError("Invalid Desktop release metadata.") from error
        if _version(version) <= _version(self.current):
            return None
        source = _git(directory, "show", f"{commit}:src/simulab_desktop/__init__.py")
        if not re.search(rf"""^__version__\s*=\s*["']{re.escape(version)}["']\s*$""", source, re.MULTILINE):
            raise UpdateError("Upstream package and application versions differ.")
        return Release(version, commit)

    def check(self) -> Release | None:
        """@brief Check main for a stable version increase without modifying working files.
        @return A pinned release, or None if nothing newer is available.
        """
        root = self.checkout
        if root is None:
            # A wheel has no Git history. Fetch only the metadata blobs on demand.
            with TemporaryDirectory(prefix="simulab-release-") as temp:
                directory = Path(temp)
                _git(directory, "clone", "--no-checkout", "--single-branch", "--branch", "main",
                     "--depth=1", "--filter=blob:none", self.repository, ".")
                return self._read_release(directory, _git(directory, "rev-parse", "HEAD"))

        origin = _git(root, "remote", "get-url", "origin") if (root / ".git").exists() else ""
        if origin.removesuffix(".git") != self.repository.removesuffix(".git"):
            raise UpdateError("Automatic updates require the official Desktop checkout.")
        refs = _git(root, "ls-remote", "--exit-code", self.repository, "refs/heads/main").split()
        if len(refs) != 2 or refs[1] != "refs/heads/main" or not re.fullmatch("[0-9a-f]{40}", refs[0]):
            raise UpdateError("Invalid Desktop main revision.")
        commit = refs[0]
        if commit != _git(root, "rev-parse", "HEAD"):
            _git(root, "fetch", "--no-write-fetch-head", "--no-tags", self.repository, commit)
        elif not self.frozen:
            return None
        # A frozen app can be older than its already-updated source checkout.
        release = self._read_release(root, commit)
        if release:
            if (_git(root, "branch", "--show-current") != "main"
                    or _git(root, "status", "--porcelain", "--untracked-files=normal")):
                raise UpdateError(f"Version {release.version} is available. Save local code changes on a clean main branch first.")
            _git(root, "merge-base", "--is-ancestor", "HEAD", commit,
                 message="Local Desktop commits diverged from upstream. Automatic updating is paused.")
        return release

    def install(self, release: Release) -> None:
        """@brief Revalidate the approved revision and apply it only after normal application shutdown."""
        if getattr(sys, "frozen", False) or self.frozen and self.checkout is None:
            raise UpdateError("A frozen installation needs its Desktop source checkout and build environment.")
        if self.check() != release:
            raise UpdateError("The release changed. Check for updates again.")
        pip = [sys.executable, "-P", "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
        if self.checkout is None:
            _run(self.profile, [*pip, f"git+{self.repository}@{release.commit}"],
                 "Could not install the approved release with pip.", timeout=300)
            return
        _git(self.checkout, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", release.commit,
             message="Could not fast-forward the Desktop checkout safely.")
        if self.frozen:
            _rebuild(self.checkout)
            return
        _run(self.checkout, [*pip, "--editable", "."],
             "Desktop source was updated. Run Setup.ps1 to finish installing its dependencies.", timeout=300)


def launch_update(profile: Path, release: Release, restart_args: list[str]) -> None:
    """@brief Launch an independent installer after Qt has closed, freeing the Windows entry point."""
    service = SoftwareUpdates.desktop(profile)
    python, directory = sys.executable, None
    environment = os.environ.copy()
    if service.frozen:
        directory = service.checkout
        if directory is None:
            raise UpdateError("A standalone copy requires a new Desktop build folder.")
        python = str(_build_python(directory))
        restart_args = ["--frozen-from", service.current, *restart_args]
        # The installer must run in the checkout's Python, outside PyInstaller's DLL search path.
        environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if sys.platform == "win32" and hasattr(sys, "_MEIPASS"):
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([python, "-P", "-m", "simulab_desktop.services.software_updates",
                      str(profile), release.version, release.commit, *restart_args],
                     env=environment, cwd=directory, creationflags=_HIDDEN, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def _install_and_restart(service: SoftwareUpdates, release: Release, args: list[str]) -> None:
    try:
        service.install(release)
        result, message = "installed", ""
    except (UpdateError, OSError) as error:
        result, message = "failed", str(error)
    try:
        service.record(release, result, message)
    finally:
        # Suppress a second update prompt if the install failed and we restored the old app.
        launcher = ([str(_executable(service.checkout))] if service.frozen and service.checkout
                    else [sys.executable, "-P", "-m", "simulab_desktop"])
        subprocess.Popen([*launcher, *args],
                         env=dict(os.environ, SIMULAB_UPDATE_RESULT=message or "installed"),
                         creationflags=_HIDDEN)


if __name__ == "__main__":
    installer = SoftwareUpdates.desktop(Path(sys.argv[1]))
    arguments = sys.argv[4:]
    if arguments[:1] == ["--frozen-from"]:
        installer = replace(installer, current=arguments[1], frozen=True)
        arguments = arguments[2:]
    _install_and_restart(installer, Release(*sys.argv[2:4]), arguments)
