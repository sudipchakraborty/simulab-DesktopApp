"""Exercise non-destructive two-device design synchronization independently of Qt."""

import pytest

from simulab_desktop.core.documents import new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.services.data_sync import DataSync, SyncConfig
from simulab_desktop.services.git_transport import GitTransportError
from simulab_desktop.services.sync_files import DesignFiles


class Remote:
    def __init__(self):
        self.tree = {}
        self.checks = self.commits = 0
        self.offline = False

    def fetch(self):
        self.checks += 1
        return dict(self.tree)

    def publish(self, changes):
        if self.offline:
            raise GitTransportError("Disconnected")
        self.commits += 1
        for name, raw in changes.items():
            if raw is None:
                self.tree.pop(name)
            else:
                self.tree[name] = raw
        return True


@pytest.fixture
def devices(tmp_path):
    remote = Remote()
    return remote, *(DataSync(tmp_path / name, "test", transport=remote) for name in ("A", "B"))


def put(root, key, data):
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_device_config_rejects_secrets_and_invalid_timers():
    for remote in ["https://username:token@github.com/org/repo", "ssh://host/repo", "file:///private"]:
        assert not SyncConfig.from_settings({"dataSync": {"enabled": True, "repository": remote}}).enabled
    for seconds in (10, 30, 60, 240, 3600):
        config = SyncConfig("https://github.com/owner/data.git", seconds, True)
        assert SyncConfig.from_settings({"dataSync": config.profile()}) == config
    assert SyncConfig.from_settings({"dataSync": {"intervalSeconds": 2}}).seconds == 30


def test_only_design_files_leave_the_profile(devices):
    remote, first, second = devices
    keys = ["recovery.simulab.json", "components/op.simulab-component.json",
            "footprints/op.simulab-footprint.json", "pcb/test.simulab-pcb.json", "pcb/test.kicad_pcb",
            "3d-projects/lab/scene.simulab-3d.json", "3d-projects/lab/models/led/model.json",
            "components/recovery/symbol-draft.json", "drafts/test.simulab-footprint-draft.json"]
    for name in keys:
        put(first.files.root, name, b"{}")
    for name in ["settings.json", "recent-files.json", "3d-input/faces/me.png", "updates/history.jsonl",
                 "compiler/code.bin", "support-reports/case.zip", "private.json", "components/.hidden.json",
                 "pcb/firmware.hex", "pcb/wire.kicad_prl", "components/.kicad-edits/test.simulab-component.json",
                 "pcb-links/mapping.json", "Sync conflicts/draft.sml", "footprints/.git/config"]:
        put(first.files.root, name, b"private")
    assert set(first.run(startup=True).uploaded) == set(keys)
    assert set(remote.tree) == set(keys)
    assert not first.run().checked
    assert (remote.checks, remote.commits) == (1, 1)
    assert set(second.run(startup=True).downloaded) == set(keys)
    assert remote.commits == 1
    assert second.files.snapshot() == first.files.snapshot()


def test_external_workspace_restores_by_portable_name_and_survives_disconnection(devices, tmp_path):
    remote, first, second = devices
    registry = create_registry()
    workspace = new_workspace(registry)
    source = tmp_path / "personal" / "lab.sml"
    save_document(source, workspace, registry)
    first.files.track(source)
    put(source.parent, "other.sml", b"private")
    first.run(startup=True)
    assert remote.tree == {"Workspaces/lab.sml": source.read_bytes()}
    second.run(startup=True)
    copy = second.files.root / "Workspaces/lab.sml"
    assert copy.read_bytes() == source.read_bytes()
    workspace["circuit"]["name"] = "Other device"
    save_document(copy, workspace, registry)
    second.run()
    old = source.read_bytes()
    assert first.run(force=True).pending
    assert source.read_bytes() == old
    first.run(startup=True)
    assert source.read_bytes() == copy.read_bytes()
    assert next((first.files.root / "Sync backups").rglob("lab.sml")).read_bytes() == old
    source.unlink()
    assert first.run().pending and "Workspaces/lab.sml" in remote.tree


def test_divergent_edits_are_archived_and_never_overwrite_a_live_editor(devices):
    remote, first, second = devices
    name = "pcb/board.kicad_pcb"
    left = put(first.files.root, name, b"original")
    first.run(startup=True)
    second.run(startup=True)
    left.write_bytes(b"one")
    first.run()
    right = put(second.files.root, name, b"two")
    assert second.run().conflicts == (name,)
    assert right.read_bytes() == b"two"
    assert remote.tree[name] == b"one"
    assert second.run(startup=True).conflicts == (name,)
    assert right.read_bytes() == b"one"
    copies = (second.files.root / "Sync conflicts").rglob("*.kicad_pcb")
    assert {item.read_bytes() for item in copies} == {b"one", b"two"}
    assert not second.run().checked


def test_offline_push_retries_without_acknowledging_unpublished_bytes(devices):
    remote, first, second = devices
    put(first.files.root, "pcb/a.kicad_pcb", b"a")
    first.run(startup=True)
    second.run(startup=True)
    before = second.state.read_bytes()
    put(second.files.root, "pcb/b.kicad_pcb", b"b")
    remote.offline = True
    with pytest.raises(GitTransportError):
        second.run()
    assert second.state.read_bytes() == before
    remote.offline = False
    assert second.run().uploaded == ("pcb/b.kicad_pcb",)
    assert first.run(startup=True).downloaded == ("pcb/b.kicad_pcb",)
    (first.files.root / "pcb/b.kicad_pcb").unlink()
    first.run()
    second.run(startup=True)
    assert not (second.files.root / "pcb/b.kicad_pcb").exists()
    assert next((second.files.root / "Sync backups").rglob("b.kicad_pcb")).read_bytes() == b"b"


@pytest.mark.parametrize("bad", ["settings.json", "pcb/../../bad.kicad_pcb", "components/bad.exe",
                                  "Workspaces/bad.sml", "pcb/bad.simulab-pcb.json"])
def test_invalid_download_cannot_modify_private_state(devices, bad):
    remote, first, _ = devices
    settings = put(first.files.root, "settings.json", b"local settings")
    remote.tree[bad] = b"invalid"
    with pytest.raises((ValueError, GitTransportError)):
        first.run(startup=True)
    assert settings.read_bytes() == b"local settings"
    assert not first.state.exists()


def test_second_writer_blocks_replacement(tmp_path):
    files = DesignFiles(tmp_path)
    key = "pcb/board.kicad_pcb"
    path = put(tmp_path, key, b"new edits")
    with pytest.raises(ValueError, match="changed during sync"):
        files.install(key, b"older", b"remote")
    assert path.read_bytes() == b"new edits"


def test_conflict_copy_does_not_become_a_registered_source(tmp_path):
    files = DesignFiles(tmp_path)
    files.track(put(tmp_path, "Sync conflicts/local/draft.sml", b"draft"))
    assert not files.snapshot()
