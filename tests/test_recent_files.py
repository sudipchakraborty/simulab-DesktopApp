"""Regression coverage for the desktop's local recent-file history."""

import json
import os

import pytest

from simulab_desktop.core.recent_files import RecentFiles


def test_record_moves_existing_file_to_front_and_bounds_history(tmp_path):
    history = tmp_path / "recent-files.json"
    recent = RecentFiles(history, limit=2)
    second_window = RecentFiles(history)
    first, second, third = (tmp_path / f"{name}.json" for name in ("first", "second", "third"))
    for project in (first, second, third):
        project.touch()

    assert recent.paths() == []
    recent.record(first)
    recent.record(second)
    recent.record(first.parent / "." / first.name)
    assert second_window.paths() == [first, second]
    recent.record(third)
    assert recent.paths() == [third, first]
    assert json.loads(history.read_text(encoding="utf-8")) == [str(third), str(first)]


def test_missing_entries_and_bad_history_do_not_break_reopening(tmp_path):
    history = tmp_path / "recent-files.json"
    recent = RecentFiles(history)
    good = tmp_path / "openable.json"
    good.touch()
    history.write_text("[broken", encoding="utf-8")
    assert recent.paths() == []
    recent.record(good)
    assert recent.paths() == [good]

    history.write_text(json.dumps([None, str(tmp_path / "deleted.json"), str(good), str(tmp_path)]),
                       encoding="utf-8")
    assert recent.paths() == [good]
    good.unlink()
    assert recent.paths() == []


@pytest.mark.skipif(os.name != "nt", reason="Windows path matching ignores case")
def test_windows_case_variants_refer_to_same_project(tmp_path):
    history = tmp_path / "recent-files.json"
    project = tmp_path / "Project.json"
    project.touch()
    recent = RecentFiles(history)
    recent.record(project)
    recent.record(project.with_name("PROJECT.JSON"))
    entries = recent.paths()
    assert len(entries) == 1 and entries[0].samefile(project)
