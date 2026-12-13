"""@brief Track automatic title-block dates and revisions for schematic sheets."""

from collections import defaultdict
from collections.abc import Mapping
from datetime import date
import re

from .sheets import (CUSTOM_PAPER_SIZE, TITLE_BLOCK_FIELDS, component_sheet_id, project_sheets,
                     sheet_border_inset_mm)


AUTOMATIC_TITLE_FIELDS = frozenset(("date", "revision"))
_REVISION_COUNTER = re.compile(r"(?:(.*)\.)?([0-9]+)", re.DOTALL)
_REVISION_LIMIT = TITLE_BLOCK_FIELDS["revision"][1]


def initialize_sheet_revisions(project: dict, *, day: date | None = None) -> dict:
    """@brief Fill missing title dates and revisions, including on implicit legacy sheets.
    @param project Validated schematic to initialize.
    @param day Creation date or file-date fallback. Defaults to the local date.
    @return Schematic with existing values preserved and missing fields filled.
    """
    sheets = project_sheets(project)
    stamp = (day or date.today()).isoformat()
    for sheet in sheets:
        block = sheet.setdefault("titleBlock", {})
        block["date"] = block.get("date") or stamp
        block["revision"] = block.get("revision") or "0"
    return _with_sheets(project, sheets)


def revise_sheets(previous: dict, proposed: dict, *, day: date | None = None,
                  restored_sheets: Mapping[str, dict] | None = None) -> dict:
    """@brief Update the title block according to the changed drawing objects on each sheet.
    @param previous Validated schematic before a committed edit.
    @param proposed Validated schematic after the edit.
    @param day Date of the edit. Defaults to the local date.
    @param restored_sheets Optional last descriptors of sheets reappearing during Undo or Redo.
    @return Edited schematic with revision values controlled by this function.
    """
    old_sheets = project_sheets(previous)
    new_sheets = project_sheets(proposed)
    before = {sheet["id"]: (index, sheet) for index, sheet in enumerate(old_sheets, 1)}
    old_objects = _sheet_objects(previous)
    new_objects = _sheet_objects(proposed)
    stamp = (day or date.today()).isoformat()
    for index, sheet in enumerate(new_sheets, 1):
        sheet_id = sheet["id"]
        old_index, prior = before.get(sheet_id, (0, None))
        current_objects = new_objects.get(sheet_id, {})
        changes = 0
        if prior is not None:
            previous_objects = old_objects.get(sheet_id, {})
            changes = sum(previous_objects.get(key) != current_objects.get(key)
                          for key in previous_objects.keys() | current_objects.keys())
            changes += (
                _sheet_metadata(prior, previous["name"], (old_index, len(old_sheets)))
                != _sheet_metadata(sheet, proposed["name"], (index, len(new_sheets)))
            )
        elif restored_sheets is not None and sheet_id in restored_sheets:
            prior = restored_sheets[sheet_id]
            changes = 1 + len(current_objects)

        previous_block = prior.get("titleBlock", {}) if prior is not None else {}
        block = sheet.setdefault("titleBlock", {})
        revision = previous_block.get("revision") or "0"
        block["revision"] = _advance_revision(revision, changes) if changes else revision
        block["date"] = stamp if changes else (previous_block.get("date") or stamp)
    return _with_sheets(proposed, new_sheets)


def _with_sheets(project: dict, sheets: list[dict]) -> dict:
    return project if project.get("sheets") == sheets else {**project, "sheets": sheets}


def _sheet_objects(project: dict) -> dict:
    objects = defaultdict(dict)
    placements = {}
    for component in project["components"]:
        identifier = component["id"]
        owner = component_sheet_id(component, project)
        placements[identifier] = owner
        objects[owner]["component", identifier] = _without_placement(component)
    for key in ("images", "drawings"):
        for item in project.get(key, ()):
            owner = component_sheet_id(item, project)
            objects[owner][key, item["id"]] = _without_placement(item)
    for wire in project["wires"]:
        # Validation guarantees both wire endpoints are on the same sheet.
        owner = placements[wire["from"]["componentId"]]
        objects[owner]["wire", wire["id"]] = wire
    return objects


def _without_placement(item: dict) -> dict:
    # Placement is already represented by the owning sheet's object group.
    return {key: value for key, value in item.items() if key != "sheetId"}


def _sheet_metadata(sheet: dict, project_name: str, order: tuple[int, int]) -> tuple:
    block = {key: value for key, value in sheet.get("titleBlock", {}).items()
             if key not in AUTOMATIC_TITLE_FIELDS and value}
    visible = sheet.get("showTitleBlock", True)
    metadata = {
        **sheet,
        "paperSize": sheet.get("paperSize", CUSTOM_PAPER_SIZE),
        "orientation": sheet.get("orientation", "landscape" if sheet["width"] >= sheet["height"] else "portrait"),
        "showBorder": sheet.get("showBorder", True),
        "borderInsetMm": sheet_border_inset_mm(sheet),
        "showTitleBlock": visible,
        "titleBlock": block,
    }
    printed_identification = (order, block.get("project") or project_name) if visible else None
    return metadata, printed_identification


def _advance_revision(revision: str, changes: int) -> str:
    match = _REVISION_COUNTER.fullmatch(revision)
    label, count = (match[1], int(match[2])) if match else (revision, 0)
    suffix = str(min(count + changes, 10 ** _REVISION_LIMIT - 1))
    if not label or len(suffix) >= _REVISION_LIMIT - 1:
        return suffix
    return f"{label[:_REVISION_LIMIT - len(suffix) - 1]}.{suffix}"
