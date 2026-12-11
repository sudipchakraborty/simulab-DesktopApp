"""Verify native flag width metadata round-trips without changing electrical output."""

from copy import deepcopy
import json

import pytest

from simulab_desktop.core.documents import new_workspace, parse_document, parse_project, serialize_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_geometry import strip_schematic_geometry


@pytest.mark.parametrize(
    ("kind", "width"), [("net-flag-left", 44), ("net-flag-right", 284), ("net-flag-bidirectional", 1600)],
)
def test_flag_width_is_saved_as_native_artwork(kind, width):
    registry = create_registry()
    workspace = new_workspace(registry)
    flag = registry.create(kind, 80, 120)
    flag["properties"]["netName"] = "Serial RX"
    project = workspace["circuit"]
    project["components"] = [flag]
    original = deepcopy(project)
    flag["properties"]["netFlagWidth"] = width

    reopened = parse_document(serialize_document(workspace, registry), registry)["circuit"]
    assert reopened == project
    assert registry.browser_project(reopened) == registry.browser_project(original)
    assert registry.engine_project(reopened) == registry.engine_project(original)
    strip_schematic_geometry(reopened)
    assert reopened == original


@pytest.mark.parametrize("width", [False, 43, 1601, 44.0, 52.5, "80"])
def test_invalid_explicit_flag_width_is_rejected(width):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    flag = registry.create("net-flag-right")
    flag["properties"]["netFlagWidth"] = width
    project["components"] = [flag]
    with pytest.raises(ValueError, match="Net flag width"):
        parse_project(json.dumps(project), registry)


def test_flag_width_is_reserved_for_flags():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    label = registry.create("net-label")
    label["properties"]["netFlagWidth"] = 100
    project["components"] = [label]
    with pytest.raises(ValueError, match="Net flag width"):
        parse_project(json.dumps(project), registry)
