"""Verify durable schematic links and conservative legacy board matching."""

import os

import pytest

from simulab_desktop.pcb.project import board_path_for
from simulab_desktop.pcb.simulation_links import SimulationPcbLinks, find_existing_pcb


def _linked_pair(directory, name):
    manifest = directory / f"{name}.simulab-pcb.json"
    manifest.touch()
    board = board_path_for(manifest)
    board.touch()
    return manifest, board


def test_schematic_links_persist_independently_and_bind_recovery_revision(tmp_path):
    directory = tmp_path / "links"
    schematic = tmp_path / "Indicator.simulab.json"
    another = tmp_path / "Other.simulab.json"
    recovery = tmp_path / "recovery.simulab.json"
    manifest, second = (tmp_path / name for name in ("indicator.simulab-pcb.json", "other.simulab-pcb.json"))
    links = SimulationPcbLinks(directory)
    assert links.get(schematic) is None
    links.record(schematic, manifest)
    links.record(another, second)
    links.record(recovery, manifest, revision="snapshot-a")
    links.record(recovery, second, revision="snapshot-b")

    reopened = SimulationPcbLinks(directory)
    alias = schematic.with_name(schematic.name.swapcase()) if os.name == "nt" else schematic
    assert reopened.get(alias).manifest == manifest
    assert reopened.get(another).manifest == second
    assert reopened.get(recovery) is None
    assert reopened.get(recovery, revision="snapshot-a") is None
    assert reopened.get(recovery, revision="snapshot-b").manifest == second
    assert len(list(directory.iterdir())) == 3


def test_detached_recovery_is_distinct_from_default_discovery(tmp_path):
    recovery = tmp_path / "recovery.simulab.json"
    links = SimulationPcbLinks(tmp_path / "links")
    links.record(recovery, None, revision="copy")

    assert links.get(recovery, revision="copy").manifest is None
    assert links.get(recovery, revision="different") is None
    links.forget(recovery)
    assert links.get(recovery, revision="copy") is None


def test_legacy_matching_reads_only_companion_boards_and_matches_ids(tmp_path):
    _, foreign = _linked_pair(tmp_path, "Indicator")
    manifest, matching = _linked_pair(tmp_path, "A Different Name")
    (tmp_path / "raw.kicad_pcb").touch()
    (tmp_path / "missing.simulab-pcb.json").touch()
    seen = set()

    def inspect(board):
        seen.add(board)
        return {"managed_ids": {foreign: ["foreign"], matching: ["shared", "removed"]}[board]}

    assert find_existing_pcb(tmp_path, {"shared", "new"}, inspect) == manifest
    assert seen == {foreign, matching}


def test_opened_board_disambiguates_matching_local_projects(tmp_path):
    _, first = _linked_pair(tmp_path, "First")
    manifest, second = _linked_pair(tmp_path, "Second")

    def inspect(board):
        assert board in {first, second}
        return {"managed_ids": ["shared"]}

    with pytest.raises(ValueError, match="Open the intended PCB"):
        find_existing_pcb(tmp_path, {"shared"}, inspect)
    assert find_existing_pcb(tmp_path, {"shared"}, inspect, opened=second) == manifest


def test_explicit_standalone_board_retains_path_and_reports_read_failure(tmp_path):
    board = tmp_path / "outside.kicad_pcb"
    board.touch()
    directory = tmp_path / "local"

    def inspect(path):
        assert path == board
        return {"managed_ids": ["component"]}

    def failed(path):
        raise OSError(f"Cannot read {path.name}")

    assert find_existing_pcb(directory, {"component"}, inspect, opened=board) == board
    with pytest.raises(OSError, match="Cannot read outside.kicad_pcb"):
        find_existing_pcb(directory, {"component"}, failed, opened=board)
