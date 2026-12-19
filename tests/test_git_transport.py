"""Exercise Git data transfer with isolated real bare repositories."""

from pathlib import Path
import shutil
import subprocess

import pytest

from simulab_desktop.services import git_transport as transport
from simulab_desktop.services.git_transport import GitTransport, GitTransportError, validate_data_path


def git(directory: Path, *args: str, payload: bytes = b"") -> bytes:
    return subprocess.run(
        ["git", "-C", str(directory), "-c", "user.name=Test", "-c", "user.email=test@localhost",
         "-c", "commit.gpgSign=false", "-c", "core.hooksPath=disabled", *args],
        input=payload, capture_output=True, check=True, timeout=30,
    ).stdout


@pytest.fixture
def remote(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git is required for repository integration tests")
    path = tmp_path / "data repository.git"
    git(tmp_path, "init", "--bare", "--initial-branch=main", "--template=", str(path))
    return path


def test_two_devices_round_trip_binary_data_without_checkout_or_empty_commits(remote, tmp_path, monkeypatch):
    one = GitTransport(tmp_path / "laptop", str(remote))
    two = GitTransport(tmp_path / "desktop", str(remote))
    assert one.fetch() == {}
    assert one.publish({}) is False
    files = {f"components/part {i}.json": str(i).encode() for i in range(70)}
    files["boards/café #1.sml"] = b"data 4\nabcd\n\ndone\n\x00\xff\r\n"
    files["empty"] = b""
    # The caller's own Git worktree must never be the destination.
    with monkeypatch.context() as inherited:
        inherited.setenv("GIT_DIR", str(tmp_path / "unrelated"))
        inherited.setenv("GIT_INDEX_FILE", str(tmp_path / "unrelated-index"))
        assert one.publish(files)
    assert not (tmp_path / "unrelated").exists()
    assert not (tmp_path / "unrelated-index").exists()
    assert not (tmp_path / "laptop" / "data").exists()
    received = two.fetch()
    assert received == files
    received.clear()
    with monkeypatch.context() as monitor:
        commands, run = [], GitTransport._git

        def record(worker, command, *args, **kwargs):
            commands.append(command)
            return run(worker, command, *args, **kwargs)

        monitor.setattr(GitTransport, "_git", record)
        assert two.fetch() == files
        assert commands == ["ls-remote"]
        restarted = GitTransport(tmp_path / "laptop", str(remote))
        assert restarted.fetch() == files
        assert commands == ["ls-remote", "ls-remote", "ls-tree", "cat-file"]
    assert two.publish({**files, "never existed": None}) is False
    assert two.publish({"components/part 0.json": b"new", "empty": None})
    del files["empty"]
    files["components/part 0.json"] = b"new"
    assert one.fetch() == files
    assert git(remote, "rev-list", "--count", "main").strip() == b"2"


def test_non_fast_forward_failure_requires_refetch_preserves_other_paths(remote, tmp_path):
    blob = git(remote, "hash-object", "-w", "--stdin", payload=b"keep").strip()
    tree = git(remote, "mktree", payload=b"100644 blob " + blob + b"\tREADME.md\n").strip()
    seed = git(remote, "commit-tree", tree.decode(), "-m", "Seed").strip().decode()
    git(remote, "update-ref", "refs/heads/main", seed)
    first = GitTransport(tmp_path / "a", str(remote))
    stale = GitTransport(tmp_path / "b", str(remote))
    assert first.fetch() == stale.fetch() == {}
    assert first.publish({"new": b"from first"})
    with pytest.raises(GitTransportError, match="push"):
        stale.publish({"new": b"stale"})
    with pytest.raises(GitTransportError, match="fetch"):
        stale.publish({"new": b"stale"})
    assert stale.fetch() == {"new": b"from first"}
    assert stale.publish({"second": b"from second"})
    assert first.fetch() == {"new": b"from first", "second": b"from second"}
    assert git(remote, "show", "main:README.md") == b"keep"
    assert git(remote, "rev-list", "--count", "main").strip() == b"3"


def test_reject_remote_symlink_and_oversized_objects_before_reading(remote, tmp_path, monkeypatch):
    blob = git(remote, "hash-object", "-w", "--stdin", payload=b"../../outside").strip()
    reader = GitTransport(tmp_path / "cache", str(remote))
    monkeypatch.setattr(transport, "MAX_FILE_BYTES", 8)
    for mode, expected in ((b"120000", "regular"), (b"100644", "size")):
        files = git(remote, "mktree", payload=mode + b" blob " + blob + b"\tfile.json\n").strip()
        tree = git(remote, "mktree", payload=b"040000 tree " + files + b"\tdata\n").strip()
        commit = git(remote, "commit-tree", tree.decode(), "-m", "Bad data").strip().decode()
        git(remote, "update-ref", "refs/heads/main", commit)
        with pytest.raises(GitTransportError, match=expected):
            reader.fetch()
    assert not (tmp_path / "outside").exists()


@pytest.mark.parametrize("key", [
    "", "/abs", "../parent", "dir/.git/config", "dir\\child", "dir//child", "dir/.",
    "C:/drive", "dir/file:ads", "dir/CON.txt", "a/NUL ", "a/trailing.", "a\nD data/file",
])
def test_invalid_portable_data_keys(key):
    with pytest.raises(GitTransportError):
        validate_data_path(key)


def test_https_and_unc_repo_checks_do_not_probe_network_paths(monkeypatch):
    monkeypatch.setattr(Path, "is_file", lambda _: pytest.fail("Unexpected network path probe"))
    assert transport.repository_allowed("https://github.com/owner/private.git")
    assert not transport.repository_allowed("https://github.com/owner/repo?secret")
    assert not transport.repository_allowed(r"\\server\share\repo.git")
    assert not transport.repository_allowed("//server/share/repo.git")


def test_git_auth_timeout_is_noninteractive_bounded_and_sanitized(tmp_path, monkeypatch):
    events = []

    class SlowGit:
        pid = 100_000_000

        def __init__(self, command, **options):
            assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"
            assert options["env"]["GCM_INTERACTIVE"] == "Never"
            assert options["stdin"] == options["stderr"] == subprocess.DEVNULL

        def communicate(self, payload, timeout):
            assert 0 < timeout <= 5
            raise subprocess.TimeoutExpired("secret", timeout)

        def kill(self):
            events.append("kill")

        def wait(self):
            events.append("wait")

    monkeypatch.setattr(subprocess, "Popen", SlowGit)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: events.append("tree"))
    monkeypatch.setattr(transport.os, "killpg", lambda *a: events.append("tree"), raising=False)
    worker = GitTransport(tmp_path / "cache", "https://github.com/owner/repo.git", timeout=5)
    with pytest.raises(GitTransportError, match="timed out") as error:
        worker.fetch()
    assert "secret" not in str(error.value)
    assert events == ["tree", "kill", "wait"]


@pytest.mark.parametrize("url", [
    "git@github.com:user/project.git", "file:///tmp/repo", "https://github.com.evil.invalid/user/project",
    "https://secret@github.com/user/repo", "https://github.com/user/../repo", "--upload-pack=secret",
])
def test_reject_unsafe_remote_without_logging_credentials(tmp_path, url):
    with pytest.raises(GitTransportError) as error:
        GitTransport(tmp_path / "cache", url)
    assert "secret" not in str(error.value)


def test_never_reinitialize_unrelated_cache_or_write_after_failed_fetch(remote, tmp_path):
    directory = tmp_path / "other"
    directory.mkdir()
    (directory / "sentinel").write_text("unchanged")
    with pytest.raises(GitTransportError):
        GitTransport(directory, str(remote)).fetch()
    assert [entry.name for entry in directory.iterdir()] == ["sentinel"]
    worker = GitTransport(tmp_path / "owned", str(remote))
    assert worker.fetch() == {}
    remote.rename(tmp_path / "offline")
    with pytest.raises(GitTransportError) as error:
        worker.fetch()
    assert str(remote) not in str(error.value)
    with pytest.raises(GitTransportError, match="fetch"):
        worker.publish({"key": b"content"})


@pytest.mark.parametrize("updates", [
    {"one": b"", "ONE": b""}, {"file": b"", "file/child": b""},
    {"x": b"a" * 9}, {"a": b"123456", "b": b"123456"}, {"dots/.gitconfig": b""},
])
def test_reject_invalid_proposed_tree_before_push(tmp_path, monkeypatch, updates):
    monkeypatch.setattr(transport, "MAX_FILE_BYTES", 8)
    monkeypatch.setattr(transport, "MAX_TOTAL_BYTES", 10)
    worker = GitTransport(tmp_path / "cache", "https://github.com/example/sync.git")
    worker._snapshot = {}
    monkeypatch.setattr(worker, "_git", lambda *a, **kw: pytest.fail("Unexpected Git command"))
    with pytest.raises(GitTransportError):
        worker.publish(updates)
