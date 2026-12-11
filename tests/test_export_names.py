"""Verify deterministic export suggestions and compatibility with older settings."""

from datetime import date

import pytest

from simulab_desktop.core.export_names import (
    DEFAULT_EXPORT_NAME_PRESET,
    EXPORT_NAME_PRESETS,
    export_file_stem,
    export_name_preferences,
    validate_export_pattern,
)


def test_export_presets_and_custom_date_tokens():
    today = date(2026, 2, 3)
    assert export_file_stem("Controller board", EXPORT_NAME_PRESETS[DEFAULT_EXPORT_NAME_PRESET], today) == "Controller board_030226"
    assert export_file_stem("Controller board", EXPORT_NAME_PRESETS["date_project"], today) == "030226_Controller board"
    pattern = "{yyyy}-{mm}-{dd}_{project}_{yyyymmdd}"
    assert export_file_stem("本体", pattern, today) == "2026-02-03_本体_20260203"


def test_export_preferences_validate_old_and_damaged_settings():
    defaults = (DEFAULT_EXPORT_NAME_PRESET, EXPORT_NAME_PRESETS[DEFAULT_EXPORT_NAME_PRESET])
    assert export_name_preferences({}) == defaults
    assert export_name_preferences({"exportNamePreset": [], "exportNamePattern": {}}) == defaults
    assert export_name_preferences({"exportNamePreset": "custom", "exportNamePattern": "  {project} {yyyy} "}) == (
        "custom", "{project} {yyyy}",
    )


@pytest.mark.parametrize("pattern", [" ", "..", "../{project}", "{project.name}", "{project!r}", "{date}", "{mm"])
def test_custom_pattern_rejects_paths_and_unsupported_fields(pattern):
    with pytest.raises(ValueError):
        validate_export_pattern(pattern)


def test_project_names_are_safe_filename_suggestions():
    assert export_file_stem('Bench: "One"/A\\B', "{project}") == "Bench_ _One__A_B"
    assert export_file_stem("CON.txt", "{project}") == "_CON.txt"
    assert export_file_stem("...", "{project}") == "Untitled"
    long_name = export_file_stem("測" * 200, "{project}_{ddmmyy}", date(2026, 2, 3))
    assert len(long_name.encode("utf-8")) <= 240 and long_name.endswith("_030226")
