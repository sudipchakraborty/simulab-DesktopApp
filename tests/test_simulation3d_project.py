"""Round-trip the scene and its separate per-model asset folders."""

from dataclasses import replace
from zipfile import ZipFile

import pytest

from simulab_desktop.simulation3d.project import (
    MANIFEST, SceneProject, bundled_assets, export_project, import_project, load_project, save_project,
)


def test_project_and_zip_preserve_every_model_folder_and_instance(tmp_path):
    library = bundled_assets()
    project = SceneProject("Robot cell")
    for count, asset in enumerate(library.values()):
        project, _ = project.with_item(asset, position=(count * .8, .4, 0), component_id=f"part-{count}")
    item = project.items[0]
    project = replace(project, items=(replace(item, yaw=25., component_id="arm"), *project.items[1:]))

    folder = tmp_path / "Robot cell"
    revision = save_project(folder, project)
    assert load_project(folder) == (project, revision)
    archive = tmp_path / "robot-cell.zip"
    export_project(archive, project)
    with ZipFile(archive) as package:
        assert set(package.namelist()) == {MANIFEST, *(f"models/{key}/model.json" for key in library)}
    restored = import_project(archive)
    imported = tmp_path / "Moved project"
    save_project(imported, restored)
    assert load_project(imported)[0] == project
    for key, asset in library.items():
        assert (imported / "models" / key / "model.json").read_bytes() == asset.content


def test_scene_save_checks_revision_and_preserves_edited_model_file(tmp_path):
    asset = bundled_assets()["arm-6dof"]
    project, _ = SceneProject().with_item(asset)
    revision = save_project(tmp_path, project)
    newer = replace(project, name="Adjusted scene")
    new_revision = save_project(tmp_path, newer, expected_revision=revision)
    with pytest.raises(ValueError, match="changed on disk"):
        save_project(tmp_path, project, expected_revision=revision)
    local_model = tmp_path / "models" / asset.definition.id / "model.json"
    local_edit = asset.content + b"\n"
    local_model.write_bytes(local_edit)
    with pytest.raises(ValueError, match="model .* changed"):
        save_project(tmp_path, project, expected_revision=new_revision)
    assert local_model.read_bytes() == local_edit
    assert load_project(tmp_path)[0].name == "Adjusted scene"


def test_import_rejects_archive_paths_outside_the_model_folders(tmp_path):
    archive = tmp_path / "invalid.zip"
    export_project(archive, SceneProject())
    with ZipFile(archive, "a") as package:
        package.writestr("../unexpected.json", "{}")
    with pytest.raises(ValueError, match="unexpected"):
        import_project(archive)
