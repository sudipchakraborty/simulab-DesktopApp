"""Exercise release checks against disposable Git repositories and the native update prompt."""

import json
import os
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from simulab_desktop.services import software_updates as updates
from simulab_desktop.services.software_updates import Release, SoftwareUpdates, UpdateError
from simulab_desktop.ui import software_updates as ui


def git(path, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=SimuLab Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args], cwd=path, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()


def publish(path, version, *, runtime_version=None):
    (path / "pyproject.toml").write_text(
        f'[project]\nname = "simulab-desktop"\nversion = "{version}"\n', encoding="utf-8")
    (path / "src/simulab_desktop/__init__.py").write_text(
        f'__version__ = "{runtime_version or version}"\n', encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "--allow-empty", "-m", "Release " + version)
    return Release(version, git(path, "rev-parse", "HEAD"))


@pytest.fixture
def source(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git required to create a local release channel.")
    remote = tmp_path / "upstream"
    (remote / "src/simulab_desktop").mkdir(parents=True)
    git(remote, "init", "-b", "main")
    publish(remote, "0.9.0")
    local = tmp_path / "checkout"
    git(tmp_path, "clone", remote.as_uri(), str(local))
    profile = tmp_path / "local profile"
    profile.mkdir()
    return remote, SoftwareUpdates(profile, local, "0.9.0", remote.as_uri())


@pytest.fixture
def pip_invocations(monkeypatch):
    # Check real Git behavior. Never install anything into the test interpreter.
    calls = []
    run = updates._run

    def capture(directory, command, *args, **kwargs):
        if command[0] == "git":
            return run(directory, command, *args, **kwargs)
        calls.append((directory, command))

    monkeypatch.setattr(updates, "_run", capture)
    return calls


def test_checkout_ignores_same_and_older_versions_then_fast_forwards(source, pip_invocations):
    upstream, service = source
    before = git(service.checkout, "rev-parse", "HEAD")
    assert service.check() is None
    publish(upstream, "0.9.0")
    assert service.check() is None
    publish(upstream, "0.8.0")
    assert service.check() is None
    release = publish(upstream, "0.10.0")
    assert service.check() == release
    assert git(service.checkout, "rev-parse", "HEAD") == before and not pip_invocations
    service.install(release)
    assert git(service.checkout, "rev-parse", "HEAD") == release.commit
    [(directory, command)] = pip_invocations
    assert directory == service.checkout and command[-2:] == ["--editable", "."]
    assert not service.check()


def test_wheel_checks_main_and_pins_install_to_approved_commit(source, pip_invocations):
    upstream, source_service = source
    service = SoftwareUpdates(source_service.profile, None, "0.9.0", source_service.repository)
    release = publish(upstream, "0.10.0")
    assert service.check() == release
    service.install(release)
    [(directory, command)] = pip_invocations
    assert directory == service.profile
    assert command[-1] == f"git+{service.repository}@{release.commit}"


@pytest.mark.parametrize("change", ("dirty", "branch", "diverged", "new-release", "origin"))
def test_install_rechecks_checkout_and_remote_after_confirmation(source, pip_invocations, change):
    upstream, service = source
    release = publish(upstream, "1.0.0")
    assert service.check() == release
    root = service.checkout
    if change == "dirty":
        (root / "pyproject.toml").write_text("Unsaved changes")
    elif change == "branch":
        git(root, "checkout", "-b", "dev")
    elif change == "diverged":
        git(root, "commit", "--allow-empty", "-m", "Local work")
    elif change == "new-release":
        publish(upstream, "1.0.1")
    else:
        git(root, "remote", "set-url", "origin", "file:///wrong")
    before = git(root, "rev-parse", "HEAD"), (root / "pyproject.toml").read_bytes()
    with pytest.raises(UpdateError):
        service.install(release)
    assert (git(root, "rev-parse", "HEAD"), (root / "pyproject.toml").read_bytes()) == before
    assert not pip_invocations


def test_rejects_inconsistent_and_prerelease_metadata(source):
    upstream, service = source
    publish(upstream, "1.5.0", runtime_version="0.9.0")
    with pytest.raises(UpdateError, match="versions differ"):
        service.check()
    publish(upstream, "1.5.0-rc1")
    with pytest.raises(UpdateError, match="stable"):
        service.check()


def test_failed_install_logs_and_restarts_without_reprompt(tmp_path, monkeypatch):
    service = SoftwareUpdates(tmp_path, None)
    release = Release("2.0.0", "a" * 40)
    requests = []
    monkeypatch.setattr(SoftwareUpdates, "check", lambda self: None)
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: requests.append((args, kw)))
    updates._install_and_restart(service, release, ["--data-dir", str(tmp_path)])
    entry = json.loads((tmp_path / "updates/history.jsonl").read_text())
    assert entry["decision"] == "failed" and entry["commit"] == release.commit
    [(args, options)] = requests
    assert "release changed" in options["env"]["SIMULAB_UPDATE_RESULT"]
    assert args[-2:] == ["--data-dir", str(tmp_path)]


def test_installer_handoff_does_not_use_configured_data_remote(tmp_path, monkeypatch):
    profile = tmp_path / "device profile"
    profile.mkdir()
    (profile / "settings.json").write_text('{"dataSync":{"repository":"https://github.com/other/data"}}')
    requests = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: requests.append((args, kw)))
    release = Release("2.0.0", "a" * 40)
    updates.launch_update(profile, release, ["--data-dir", str(profile)])
    [(args, _)] = requests
    assert args[1:4] == ["-P", "-m", "simulab_desktop.services.software_updates"]
    assert args[4:] == [str(profile), release.version, release.commit, "--data-dir", str(profile)]
    assert SoftwareUpdates.desktop(profile).repository == updates.DESKTOP_REPOSITORY


def test_frozen_install_starts_checkout_interpreter_and_relaunches_executable(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / ".git").mkdir()
    (root / "Build-Desktop.ps1").touch()
    executable = updates._executable(root)
    executable.parent.mkdir(parents=True)
    executable.touch()
    python = updates._build_python(root)
    python.parent.mkdir(parents=True)
    python.touch()
    requests = []
    release = Release("2.0.0", "b" * 40)
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: requests.append((args, kw)))
    with monkeypatch.context() as runtime:
        runtime.setattr(updates.sys, "frozen", True, raising=False)
        runtime.setattr(updates.sys, "executable", str(executable))
        service = SoftwareUpdates.desktop(root)
        assert service.frozen and service.checkout == root
        updates.launch_update(root, release, ["--data-dir", str(root)])
    [(args, options)] = requests
    assert args[0] == str(python) and "--frozen-from" in args and options["cwd"] == root
    assert options["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    monkeypatch.setattr(SoftwareUpdates, "install", lambda self, release: None)
    updates._install_and_restart(service, release, ["--data-dir", str(root)])
    assert requests[-1][0] == [str(executable), "--data-dir", str(root)]


@pytest.mark.parametrize("failed", (False, True))
def test_frozen_rebuild_keeps_previous_build_and_restores_on_error(tmp_path, monkeypatch, failed):
    root = tmp_path.resolve()
    executable = updates._executable(root)
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"prior")

    def build(directory, args, *other, **kwargs):
        assert directory == root and args[-1] == str(root / "Build-Desktop.ps1")
        assert not executable.parent.exists()
        (executable.parent / "_internal").mkdir(parents=True)
        executable.write_bytes(b"new")
        if failed:
            raise UpdateError("Build error")

    monkeypatch.setattr(updates, "_run", build)
    if failed:
        with pytest.raises(UpdateError, match="Build error"):
            updates._rebuild(root)
        assert executable.read_bytes() == b"prior"
    else:
        updates._rebuild(root)
        assert executable.read_bytes() == b"new"
        [backup] = executable.parent.parent.glob("SimuLabDesktop-previous-*")
        assert (backup / executable.name).read_bytes() == b"prior"


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self._closing = self.veto = False
        self.output = []

    def closeEvent(self, event):
        self._closing = not self.veto
        event.setAccepted(self._closing)


def test_standalone_executable_has_no_automatic_installer(qtbot, tmp_path, monkeypatch):
    window = Window()
    qtbot.addWidget(window)
    window.show()
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updates.sys, "executable", str(tmp_path / "SimuLabDesktop.exe"))
    controller = ui.SoftwareUpdateController(window, tmp_path)
    release = Release("2.0.0", "b" * 40)

    def dismiss():
        prompt = QApplication.activeModalWidget()
        assert "standalone" in prompt.informativeText()
        assert [button.text() for button in prompt.buttons()] == ["Later"]
        prompt.defaultButton().click()

    QTimer.singleShot(0, dismiss)
    controller._offer(release)
    assert window.isVisible() and controller.pending is None
    with pytest.raises(UpdateError, match="standalone"):
        updates.launch_update(tmp_path, release, [])


@pytest.mark.parametrize(("button", "decision"), (("Later", "later"), ("Update now", "accepted"),
                                                   ("Update now", "canceled")))
def test_native_choice_persists_and_waits_for_normal_close(qtbot, tmp_path, monkeypatch, button, decision):
    window = Window()
    window.veto = decision == "canceled"
    qtbot.addWidget(window, before_close_func=lambda w: setattr(w, "veto", False))
    window.show()
    service = SoftwareUpdates(tmp_path, None)
    release = Release("2.0.0", "1" * 40)
    starts = []
    monkeypatch.setattr(ui, "launch_update", lambda *args: starts.append(args))
    controller = ui.SoftwareUpdateController(window, tmp_path, tmp_path, [tmp_path / "plugin.py"], service=service)

    def click():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QMessageBox) and dialog.defaultButton().text() == "Later"
        next(item for item in dialog.buttons() if item.text() == button).click()

    QTimer.singleShot(0, click)
    controller._offer(release)
    entry = json.loads((tmp_path / "updates/history.jsonl").read_text())
    assert entry["decision"] == decision and entry["version"] == "2.0.0" and entry["time"]
    assert not starts
    controller.finish()
    controller.finish()
    if decision == "accepted":
        assert not window.isVisible()
        assert starts == [(tmp_path, release, ["--data-dir", str(tmp_path), "--plugin", str(tmp_path / "plugin.py")])]
    else:
        assert window.isVisible() and not starts


@pytest.mark.parametrize("closing", (False, True))
def test_background_check_is_nonblocking_and_quiet_during_close(qtbot, tmp_path, monkeypatch, closing):
    monkeypatch.delenv("SIMULAB_UPDATE_RESULT", raising=False)
    window = Window()
    qtbot.addWidget(window)
    window.show()
    trigger = threading.Event()
    worker_threads = []

    def offline():
        worker_threads.append(threading.current_thread())
        trigger.wait(3)
        raise UpdateError("Offline")

    controller = ui.SoftwareUpdateController(window, tmp_path, service=SimpleNamespace(check=offline))
    controller.start()
    window._closing = closing
    trigger.set()
    qtbot.waitUntil(lambda: not controller.timer.isActive())
    assert worker_threads and worker_threads[0] is not threading.current_thread()
    assert window.output == ([] if closing else ["Software update check: Offline"])
