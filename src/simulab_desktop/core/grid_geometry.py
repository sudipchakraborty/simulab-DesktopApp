"""@brief Unit-independent grid calculations shared by native drawing tools."""

from math import ceil, floor, log2


def visible_grid_step(spacing: float, scale: float, minimum_pixels: float = 12) -> float:
    """@brief Thin a physical grid at low zoom while retaining its snap alignment.
    @param spacing Actual snap spacing in drawing coordinates.
    @param scale Visible pixels per drawing unit.
    @param minimum_pixels Target minimum distance between rendered lines or dots.
    @return An integer multiple of the snap spacing.
    """
    ratio = minimum_pixels / (spacing * scale)
    return spacing * 2 ** max(0, ceil(log2(ratio)))


def snap_grid_coordinate(value: float, spacing: float, limit: float) -> float:
    """@brief Keep a coordinate within document bounds and on the selected grid.
    @param value Candidate coordinate in drawing coordinates.
    @param spacing Snap spacing in the same units, or zero for free placement.
    @param limit Maximum absolute coordinate.
    @return Bounded placement coordinate.
    """
    if not spacing:
        return min(limit, max(-limit, value))
    max_index = floor(limit / spacing)
    index = min(max_index, max(-max_index, round(value / spacing)))
    return index * spacing
