"""@brief Save an independent 3D scene and its per-model folders as a portable project."""

from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
from pathlib import Path
import re
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from ..core.local_files import file_write_lock, write_atomic_bytes
from .models import BUNDLED_MODEL_DIRECTORY, ModelDefinition, parse_model


MANIFEST = "scene.simulab-3d.json"
MAX_OBJECTS = 48
MAX_MODELS = 32
MAX_FILE_SIZE = 256 * 1024
MAX_ARCHIVE_SIZE = 12 * 1024 * 1024
_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_MODEL_PATH = re.compile(r"models/([a-z][a-z0-9-]{0,63})/model\.json")


@dataclass(frozen=True, slots=True)
class ModelAsset:
    """@brief Validated model metadata and its original portable JSON bytes."""

    definition: ModelDefinition
    content: bytes


@dataclass(frozen=True, slots=True)
class SceneItem:
    """@brief One model instance with saved pose, controls and optional schematic binding."""

    id: str
    model: str
    name: str
    position: tuple[float, float, float] = (0., 0., 0.)
    yaw: float = 0.
    values: tuple[tuple[str, float], ...] = ()
    component_id: str = ""


@dataclass(frozen=True, slots=True)
class SceneProject:
    """@brief A 3D document independent of the portable circuit schema."""

    name: str = "Untitled 3D Scene"
    items: tuple[SceneItem, ...] = ()
    assets: tuple[ModelAsset, ...] = ()
    demo: str = ""

    def model_assets(self) -> dict[str, ModelAsset]:
        """@brief Index the project's model definitions by folder identifier."""
        return {asset.definition.id: asset for asset in self.assets}

    def with_item(self, asset: ModelAsset, *, name=None, position=(0., 0., 0.), component_id=""):
        """@brief Place a reusable model with a stable instance identifier."""
        if len(self.items) >= MAX_OBJECTS:
            raise ValueError(f"A 3D scene can contain at most {MAX_OBJECTS} objects.")
        model = asset.definition
        ids = {item.id for item in self.items}
        prefix = model.id[:60]
        index = next(index for index in range(1, MAX_OBJECTS + 2) if f"{prefix}-{index}" not in ids)
        item = SceneItem(f"{prefix}-{index}", model.id, name or f"{model.name} {index}",
                         position, component_id=component_id)
        models = self.model_assets()
        if model.id not in models and len(models) >= MAX_MODELS:
            raise ValueError(f"A 3D project can contain at most {MAX_MODELS} model definitions.")
        if model.id in models and models[model.id].content != asset.content:
            raise ValueError(f"The project already contains a different {model.name} model.")
        models[model.id] = asset
        return replace(self, items=(*self.items, item), assets=tuple(models.values())), item


def bundled_assets() -> dict[str, ModelAsset]:
    """@brief Read all shipped asset folders with the same validation as an imported project."""
    assets = {}
    for path in sorted(BUNDLED_MODEL_DIRECTORY.glob("*/model.json")):
        identifier = path.parent.name
        assets[identifier] = _read_asset(identifier, _read_file(path))
    return assets


def _read_file(path: Path) -> bytes:
    with path.open("rb") as source:
        data = source.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        raise ValueError(f"{path.name} exceeds the 3D project file size limit.")
    return data


def _read_asset(identifier, data):
    definition = parse_model(data)
    if definition.id != identifier:
        raise ValueError("A 3D model ID must match its folder name.")
    return ModelAsset(definition, data)


def _label(value, error, *, optional=False):
    if (not isinstance(value, str) or (not value.strip() and not optional)
            or len(value) > 120 or any(ord(character) < 32 for character in value)):
        raise ValueError(error)
    return value


def _number(value, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
        raise ValueError("A 3D object uses an invalid position, angle or control value.")
    return float(value)


def _manifest(data):
    try:
        document = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise ValueError("Could not read the 3D project manifest.") from error
    if not isinstance(document, dict) or document.get("format") != "simulab-3d" or type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError("Choose a supported SimuLab 3D project.")
    model_ids = document.get("models")
    items = document.get("objects")
    if (not isinstance(model_ids, list) or len(model_ids) > MAX_MODELS
            or any(not isinstance(key, str) or not _ID.fullmatch(key) for key in model_ids)
            or len(set(model_ids)) != len(model_ids)
            or not isinstance(items, list) or len(items) > MAX_OBJECTS):
        raise ValueError("The 3D project contains invalid object or model entries.")
    return document


def _parse_project(document, asset_bytes):
    assets = {identifier: _read_asset(identifier, asset_bytes(identifier)) for identifier in document["models"]}
    items = []
    seen = set()
    for raw in document["objects"]:
        if not isinstance(raw, dict):
            raise ValueError("The 3D project contains an invalid object.")
        identifier, model = raw.get("id"), raw.get("model")
        if (not isinstance(identifier, str) or not _ID.fullmatch(identifier) or identifier in seen
                or not isinstance(model, str) or model not in assets):
            raise ValueError("A 3D object ID is duplicated or refers to an unavailable model.")
        seen.add(identifier)
        position = raw.get("position")
        values = raw.get("values", {})
        controls = {control.id: control for control in assets[model].definition.controls}
        if not isinstance(position, list) or len(position) != 3 or not isinstance(values, dict) or values.keys() - controls.keys():
            raise ValueError("A 3D object uses invalid placement or model controls.")
        items.append(SceneItem(
            identifier, model, _label(raw.get("name"), "Enter a valid 3D object name."),
            tuple(_number(number, -1000, 1000) for number in position), _number(raw.get("yaw", 0), -360, 360),
            tuple((key, _number(value, controls[key].minimum, controls[key].maximum))
                  for key, value in sorted(values.items())),
            _label(raw.get("component", ""), "Invalid schematic link.", optional=True),
        ))
    demo = document.get("demo", "")
    if not isinstance(demo, str) or (demo and not _ID.fullmatch(demo)):
        raise ValueError("The 3D project uses an invalid demo identifier.")
    return SceneProject(_label(document.get("name"), "Enter a valid 3D project name."),
                        tuple(items), tuple(assets.values()), demo)


def _encoded(project):
    models = project.model_assets()
    document = {"format": "simulab-3d", "version": 1, "name": project.name, "models": list(models),
                "objects": [{"id": item.id, "model": item.model, "name": item.name, "position": list(item.position),
                             "yaw": item.yaw, "values": dict(item.values), "component": item.component_id}
                            for item in project.items]}
    if project.demo:
        document["demo"] = project.demo
    data = (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    _parse_project(_manifest(data), lambda identifier: models[identifier].content)
    return data, models


def _asset_path(folder, identifier):
    path = folder / "models" / identifier / "model.json"
    if not path.resolve().is_relative_to(folder):
        raise ValueError("A model folder points outside this 3D project.")
    return path


def load_project(folder: Path) -> tuple[SceneProject, str]:
    """@brief Open a project folder and return its document plus manifest revision.
    @param folder Directory holding the manifest and models subfolders.
    @return Validated scene and revision used for conflict-safe saves.
    """
    folder = Path(folder).expanduser().resolve()
    manifest = _read_file(folder / MANIFEST)
    project = _parse_project(_manifest(manifest), lambda key: _read_file(_asset_path(folder, key)))
    return project, sha256(manifest).hexdigest()


def save_project(folder: Path, project: SceneProject, *, expected_revision: str | None = None) -> str:
    """@brief Save model assets first, then publish the manifest as the commit point.
    @param folder Directory holding the manifest and models subfolders.
    @param project Scene and the model definitions it carries.
    @param expected_revision Revision from Open or previous Save, or None for a new folder.
    @return Newly committed manifest revision.
    """
    manifest, models = _encoded(project)
    folder = Path(folder).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / MANIFEST
    with file_write_lock(path, namespace="3d", conflict_message="A 3D project save is already in progress."):
        current = sha256(_read_file(path)).hexdigest() if path.exists() else None
        if current != expected_revision:
            raise ValueError("The 3D project already exists or changed on disk. Save to a new folder or reopen it.")
        missing = []
        for key, asset in models.items():
            destination = _asset_path(folder, key)
            if not destination.exists():
                missing.append((destination, asset.content))
            elif _read_file(destination) != asset.content:
                raise ValueError(f"The model in {key} changed on disk. Save the project to a new folder.")
        for destination, content in missing:
            write_atomic_bytes(destination, content)
        write_atomic_bytes(path, manifest)
    return sha256(manifest).hexdigest()


def export_project(path: Path, project: SceneProject) -> None:
    """@brief Write the active project and all its model folders to a portable ZIP."""
    manifest, models = _encoded(project)
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, manifest)
        for key, asset in sorted(models.items()):
            archive.writestr(f"models/{key}/model.json", asset.content)
    write_atomic_bytes(path, data.getvalue())


def import_project(path: Path) -> SceneProject:
    """@brief Validate a ZIP in memory without extracting arbitrary file paths."""
    path = Path(path)
    if path.stat().st_size > MAX_ARCHIVE_SIZE:
        raise ValueError("This 3D project archive is too large.")
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            if (len(members) != len(names) or len(members) > MAX_MODELS + 1 or MANIFEST not in names
                    or any(member.file_size > MAX_FILE_SIZE for member in members)
                    or any(name != MANIFEST and not _MODEL_PATH.fullmatch(name) for name in names)):
                raise ValueError("The archive contains unexpected or oversized 3D project files.")
            document = _manifest(archive.read(MANIFEST))
            if names != {MANIFEST, *(f"models/{key}/model.json" for key in document["models"])}:
                raise ValueError("The archive model folders do not match the project manifest.")
            return _parse_project(document, lambda key: archive.read(f"models/{key}/model.json"))
    except (BadZipFile, NotImplementedError, RuntimeError) as error:
        raise ValueError("Could not read the 3D project ZIP.") from error
