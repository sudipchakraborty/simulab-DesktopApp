"""Verify image asset storage, schema validation and sheet ownership without Qt."""

import hashlib
import json
import os
from struct import pack
import subprocess
import zlib

import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import new_workspace, parse_document, parse_project, serialize_document
from simulab_desktop.core.registry import create_registry


def _png(red=255):
    def chunk(kind, data):
        body = kind + data
        return pack(">I", len(data)) + body + pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes((0, red, 0, 0)))) + chunk(b"IEND", b""))


def _image(identity="diagram", sheet_id=None):
    reference = f"images/{hashlib.sha256(_png()).hexdigest()}.png"
    image = {"id": identity, "asset": reference, "position": {"x": 20, "y": -13.5}, "width": 150, "height": 84.25}
    if sheet_id is not None:
        image["sheetId"] = sheet_id
    return image


def test_images_round_trip_in_a_workspace_and_stay_out_of_runtime_projections():
    registry = create_registry()
    workspace = new_workspace(registry)
    project = workspace["circuit"]
    project["images"] = [_image(sheet_id="sheet-1")]
    assert parse_document(serialize_document(workspace, registry), registry) == workspace
    assert "images" not in registry.browser_project(project)
    assert "images" not in registry.engine_project(project)
    assert project["images"] == [_image(sheet_id="sheet-1")]


@pytest.mark.parametrize(("key", "value", "message"), [
    ("asset", "../outside.png", "asset"),
    ("asset", "images\\" + "a" * 64 + ".png", "asset"),
    ("asset", "images/" + "A" * 64 + ".png", "asset"),
    ("asset", "images/" + "a" * 64 + ".jpg", "asset"),
    ("width", 0, "image width"),
    ("height", True, "image height"),
    ("height", 100_001, "image height"),
    ("position", {"x": 100_001, "y": 0}, "image coordinate"),
    ("sheetId", "absent", "unknown sheet"),
])
def test_invalid_image_metadata_is_rejected(key, value, message):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    project["images"] = [{**_image(), key: value}]
    with pytest.raises(ValueError, match=message):
        parse_project(json.dumps(project), registry)


def test_images_require_unique_ids_and_a_bounded_list():
    from simulab_desktop.core.schematic_images import MAX_SCHEMATIC_IMAGES

    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    project["images"] = [_image(), _image()]
    with pytest.raises(ValueError, match="Duplicate.*image ID"):
        parse_project(json.dumps(project), registry)
    for invalid in ({"diagram": _image()}, [_image(str(index)) for index in range(MAX_SCHEMATIC_IMAGES + 1)]):
        project["images"] = invalid
        with pytest.raises(ValueError, match="schematic images"):
            parse_project(json.dumps(project), registry)


def test_sheet_reorder_keeps_implicit_images_and_deletion_removes_only_target_images():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    project["sheets"] = [{"id": key, "name": key, "width": 1200, "height": 800} for key in ("sheet-1", "sheet-2")]
    project["images"] = [_image("on-first"), _image("on-second", "sheet-2")]

    reordered = editing.move_sheet(project, "sheet-2", -1)
    assert [image["sheetId"] for image in reordered["images"]] == ["sheet-1", "sheet-2"]
    remainder = editing.remove_sheet(reordered, "sheet-1")
    assert remainder["images"] == [_image("on-second", "sheet-2")]
    assert parse_project(json.dumps(remainder), registry) == remainder
    assert "sheetId" not in project["images"][0]


def test_asset_store_deduplicates_and_copies_only_referenced_images(tmp_path):
    from simulab_desktop.core.schematic_images import SchematicImageStore

    source_path, destination_path = tmp_path / "source", tmp_path / "copy"
    store = SchematicImageStore(source_path)
    reference = store.add_png(_png())
    assert reference == _image()["asset"]
    assert store.add_png(_png()) == reference
    unreferenced = store.add_png(_png(80))
    assert set(path.name for path in (source_path / "images").iterdir()) == {reference.split("/")[1], unreferenced.split("/")[1]}

    store.copy_referenced({"images": [_image("first"), _image("second")]}, destination_path)
    copied = SchematicImageStore(destination_path)
    assert copied.read_png(reference) == _png()
    assert not (destination_path / unreferenced).exists()
    assert store.read_png(unreferenced) == _png(80)


def test_asset_store_rejects_invalid_missing_oversized_and_changed_content(tmp_path):
    from simulab_desktop.core.schematic_images import MAX_SCHEMATIC_IMAGE_BYTES, SchematicImageStore

    store = SchematicImageStore(tmp_path)
    with pytest.raises(ValueError, match="asset"):
        store.read_png("../outside.png")
    with pytest.raises(ValueError, match="PNG"):
        store.add_png(b"not a valid PNG")
    oversized_pixels = _png()[:16] + pack(">II", 100_000, 100_000) + _png()[24:]
    with pytest.raises(ValueError, match="pixels"):
        store.add_png(oversized_pixels)
    with pytest.raises(FileNotFoundError, match="Schematic image.*missing"):
        store.read_png(_image()["asset"])

    asset_path = tmp_path / store.add_png(_png())
    with asset_path.open("wb") as stream:
        stream.seek(MAX_SCHEMATIC_IMAGE_BYTES)
        stream.write(b"0")
    with pytest.raises(ValueError, match="size"):
        store.read_png(_image()["asset"])
    asset_path.write_bytes(_png(80))
    with pytest.raises(ValueError, match="hash"):
        store.read_png(_image()["asset"])
    assert store.add_png(_png()) == _image()["asset"]
    assert asset_path.read_bytes() == _png()


def test_asset_store_does_not_follow_redirected_images_folders(tmp_path):
    from simulab_desktop.core.schematic_images import SchematicImageStore

    external = tmp_path / "external"
    external.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    if os.name == "nt":
        subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "New-Item -ItemType Junction -Path $env:SIMULAB_TEST_IMAGE_LINK "
            "-Target $env:SIMULAB_TEST_IMAGE_TARGET -ErrorAction Stop | Out-Null",
        ], env={**os.environ, "SIMULAB_TEST_IMAGE_LINK": str(project / "images"),
                "SIMULAB_TEST_IMAGE_TARGET": str(external)}, check=True, capture_output=True)
    else:
        (project / "images").symlink_to(external, target_is_directory=True)

    with pytest.raises(ValueError, match="linked"):
        SchematicImageStore(project).add_png(_png())
    assert list(external.iterdir()) == []
