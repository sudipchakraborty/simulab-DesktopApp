"""@brief Sheet identity and positioning independent of the graphics toolkit."""

from __future__ import annotations

from copy import deepcopy

from .units import SYMBOL_UNITS_PER_MM

DEFAULT_SHEET_ID = "sheet-1"
DEFAULT_SHEET_WIDTH = 1200
DEFAULT_SHEET_HEIGHT = 800
MIN_SHEET_SIZE = 100
MAX_SHEET_SIZE = 10_000
MAX_SHEETS = 64
MAX_SHEET_NAME_LENGTH = 100
PAPER_SIZES_MM = {"A5": (148, 210), "A4": (210, 297), "A3": (297, 420), "A2": (420, 594)}
CUSTOM_PAPER_SIZE = "Custom"
SHEET_ORIENTATIONS = ("landscape", "portrait")
DEFAULT_SHEET_BORDER_INSET_MM = 3.0
TITLE_BLOCK_FIELDS = {
    "project": ("Project name", 160),
    "title": ("Drawing title", 160),
    "number": ("Drawing no.", 32),
    "author": ("Author", 160),
    "organization": ("Organization", 160),
    "date": ("Date", 24),
    "revision": ("Revision", 32),
}


def sheet_border_inset_limit_mm(width: float, height: float) -> float:
    """@brief Leave at least half the short side usable inside the drawing frame.
    @param width Sheet width in schematic scene units.
    @param height Sheet height in schematic scene units.
    @return Largest supported border inset in millimetres.
    """
    return min(width, height) / (4 * SYMBOL_UNITS_PER_MM)


def sheet_border_inset_mm(sheet: dict) -> float:
    """@brief Resolve an authored or default frame inset.
    @param sheet Valid sheet descriptor with dimensions and an optional frame inset.
    @return Border distance from the paper edge in millimetres.
    """
    default = min(DEFAULT_SHEET_BORDER_INSET_MM, sheet_border_inset_limit_mm(sheet["width"], sheet["height"]))
    return sheet.get("borderInsetMm", default)


def project_sheets(project: dict) -> list[dict]:
    """@brief Get detached sheet descriptors in document order.

    @param project A validated circuit. Older documents omit sheet metadata.
    @return The explicit sheets, or the implicit first sheet for legacy documents.
    """
    sheets = project.get("sheets")
    if sheets:
        return deepcopy(sheets)
    return [{"id": DEFAULT_SHEET_ID, "name": "Sheet 1",
             "width": DEFAULT_SHEET_WIDTH, "height": DEFAULT_SHEET_HEIGHT}]


def component_sheet_id(component: dict, project: dict) -> str:
    """@brief Resolve the placement of a component on a validated circuit.

    @param component An instance with optional explicit sheetId.
    @param project Owning project, supplying the fallback first sheet.
    @return The owning sheet's ID.
    """
    sheets = project.get("sheets")
    return component.get("sheetId") or (sheets[0]["id"] if sheets else DEFAULT_SHEET_ID)


def flatten_sheet_positions(project: dict) -> None:
    """@brief Lay sheets side by side for a consumer with a single canvas.

    @param project A detached, validated circuit whose component positions can be changed.
    """
    sheets = project_sheets(project)
    if len(sheets) == 1:
        return
    groups: dict[str, list[dict]] = {sheet["id"]: [] for sheet in sheets}
    for component in project["components"]:
        groups[component_sheet_id(component, project)].append(component)
    occupied = [parts for parts in groups.values() if parts]
    if len(occupied) < 2:
        return

    spacing = 560  # Reserve room for the bodies at the edges of the occupied sheet.
    offset = 0
    for parts in occupied:
        left = min(part["position"]["x"] for part in parts)
        width = max(part["position"]["x"] for part in parts) - left
        for part in parts:
            part["position"]["x"] += offset - left
        offset += width + spacing

    # The portable single canvas accepts x in [-100000, 100000]. Preserve each
    # sheet's spacing unless the combined occupied width cannot fit this range.
    span = offset - spacing
    if span > 100_000:
        scale = min(1, 200_000 / span)
        for part in project["components"]:
            x = (part["position"]["x"] - span / 2) * scale
            part["position"]["x"] = max(-100_000, min(100_000, x))
