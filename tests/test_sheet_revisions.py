"""Exercise the Qt-free schematic title-block revision rules."""

from copy import deepcopy
from datetime import date

from simulab_desktop.core.editing import move_sheet
from simulab_desktop.core.sheet_revisions import initialize_sheet_revisions, revise_sheets


CREATED = date(2026, 12, 7)
EDITED = date(2026, 12, 11)


def _project():
    return {
        "name": "Power supply",
        "sheets": [
            {"id": "main", "name": "Main", "width": 1200, "height": 800},
            {"id": "panel", "name": "Panel", "width": 1200, "height": 800},
        ],
        "components": [
            {"id": "source", "position": {"x": 10, "y": 15}},
            {"id": "load", "position": {"x": 40, "y": 45}},
        ],
        "wires": [
            {"id": "supply", "from": {"componentId": "source"}, "to": {"componentId": "load"}, "color": "#225533"},
        ],
    }


def _stamp(project, sheet_id):
    sheet = next(sheet for sheet in project["sheets"] if sheet["id"] == sheet_id)
    block = sheet["titleBlock"]
    return block["date"], block["revision"]


def test_initialization_preserves_existing_labels_and_supplies_legacy_fallbacks():
    legacy = {"name": "Power supply", "components": [], "wires": []}
    initialized = initialize_sheet_revisions(legacy, day=CREATED)
    assert _stamp(initialized, "sheet-1") == ("2026-12-07", "0")
    assert "sheets" not in legacy

    project = _project()
    project["sheets"][0]["titleBlock"] = {"revision": "Issued A", "date": "6 Dec 2026"}
    initialized = initialize_sheet_revisions(project, day=CREATED)
    assert _stamp(initialized, "main") == ("6 Dec 2026", "Issued A")
    assert _stamp(initialized, "panel") == ("2026-12-07", "0")
    assert initialize_sheet_revisions(initialized, day=EDITED) is initialized


def test_revision_counts_each_changed_drawing_object_and_retains_legacy_prefix():
    initial = _project()
    initial["sheets"][0]["titleBlock"] = {"revision": "A"}
    previous = initialize_sheet_revisions(initial, day=CREATED)
    proposed = deepcopy(previous)
    proposed["components"][0]["position"].update(x=30, y=35)
    proposed["wires"][0]["color"] = "#334422"
    proposed["images"] = [{"id": "panel-artwork", "sheetId": "panel"}]
    updated = revise_sheets(previous, proposed, day=EDITED)
    assert _stamp(updated, "main") == ("2026-12-11", "A.2")
    assert _stamp(updated, "panel") == ("2026-12-11", "1")
    assert _stamp(previous, "main") == _stamp(proposed, "main") == ("2026-12-07", "A")

    next_edit = deepcopy(updated)
    next_edit["components"][0]["position"]["y"] = 42
    updated_again = revise_sheets(updated, next_edit, day=date(2026, 12, 12))
    assert _stamp(updated_again, "main") == ("2026-12-12", "A.3")
    assert _stamp(updated_again, "panel") == ("2026-12-11", "1")


def test_derived_page_numbers_change_revision_once_without_recounting_implicit_placements():
    previous = initialize_sheet_revisions(_project(), day=CREATED)
    proposed = move_sheet(previous, "main", 1)
    proposed["sheets"][1]["titleBlock"]["author"] = "Drafting Team"
    updated = revise_sheets(previous, proposed, day=EDITED)
    assert _stamp(updated, "main") == ("2026-12-11", "1")
    assert _stamp(updated, "panel") == ("2026-12-11", "1")
    assert updated["sheets"][1]["titleBlock"]["author"] == "Drafting Team"


def test_renaming_project_revises_only_visible_title_blocks_using_its_fallback():
    previous = _project()
    previous["sheets"][0]["titleBlock"] = {"project": "Assembly"}
    previous = initialize_sheet_revisions(previous, day=CREATED)
    updated = revise_sheets(previous, {**previous, "name": "New supply"}, day=EDITED)
    assert _stamp(updated, "main") == ("2026-12-07", "0")
    assert _stamp(updated, "panel") == ("2026-12-11", "1")


def test_incoming_generated_fields_do_not_overwrite_an_existing_sheet():
    previous = initialize_sheet_revisions(_project(), day=CREATED)
    proposed = deepcopy(previous)
    proposed["sheets"][0]["titleBlock"] = {"date": "Override", "revision": "999"}
    assert revise_sheets(previous, proposed, day=EDITED) == previous
    assert revise_sheets(previous, previous, day=EDITED) is previous


def test_restored_sheet_continues_prior_revision_while_normal_addition_starts_at_zero():
    older = initialize_sheet_revisions(_project(), day=CREATED)
    panel = older["sheets"][1]
    panel["titleBlock"]["revision"] = "8"
    current = {**older, "sheets": [older["sheets"][0]]}
    proposed = {**older, "images": [{"id": "artwork", "sheetId": "panel"}]}

    restored = revise_sheets(current, proposed, day=EDITED, restored_sheets={"panel": panel})
    assert _stamp(restored, "panel") == ("2026-12-11", "10")
    assert _stamp(restored, "main") == ("2026-12-11", "1")
    assert _stamp(revise_sheets(current, proposed, day=EDITED), "panel") == ("2026-12-11", "0")
