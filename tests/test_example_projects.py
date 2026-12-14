"""@brief Exercise structured classroom examples from discovery through Save As."""

from hashlib import sha256
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QMenu
import pytest

from simulab_desktop.core.documents import load_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.examples import available_examples
from simulab_desktop.paths import resource_path
from simulab_desktop.pcb.project import PcbProject, board_path_for, save_pcb_project
from simulab_desktop.ui import main_window


_SOURCE = 'void setup() {\n  pinMode(LED_BUILTIN, OUTPUT);\n}\nvoid loop() {}\n'
_HEX = b":00000001FF\n"


def _example_directory(path: Path) -> Path:
    root = path / "examples" / "Classroom Blink"
    for name in ("code", "schematics", "documents"):
        (root / name).mkdir(parents=True)
    (root / "code" / "Blink.ino").write_text(_SOURCE, encoding="utf-8")
    (root / "code" / "Blink.hex").write_bytes(_HEX)
    (root / "schematics" / "workspace.json").write_bytes(resource_path("examples", "uno-blink.json").read_bytes())
    pcb_manifest = root / "schematics" / "Blink.simulab-pcb.json"
    save_pcb_project(pcb_manifest, PcbProject("Classroom Blink"))
    board_path_for(pcb_manifest).write_text("(kicad_pcb (version 20240108))\n", encoding="utf-8")
    board_path_for(pcb_manifest).with_suffix(".kicad_dru").write_text("(version 1)\n", encoding="utf-8")
    digest = sha256(json.dumps({"sketch.ino": _SOURCE}, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False).encode("utf-8")).hexdigest()
    manifest = {"schemaVersion": 1, "id": "classroom-blink", "title": "Classroom Blink",
                "category": "01.Basics", "availability": "simulation", "notes": "Observe the Arduino output.",
                "workspace": "schematics/workspace.json", "code": {"sketch.ino": "code/Blink.ino"},
                "firmware": {"path": "code/Blink.hex", "board": "uno", "sourceSha256": digest},
                "pcb": "schematics/Blink.simulab-pcb.json"}
    (root / "example.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_discover_source_and_board_package_with_independent_pcb_copy(tmp_path):
    root = _example_directory(tmp_path)
    projects, issues = available_examples(root.parent)
    assert not issues
    assert "uno-blink" in {project.identifier for project in projects}
    project = next(project for project in projects if project.identifier == "classroom-blink")
    document = project.load_workspace(create_registry()).document
    assert document["files"] == [{"name": "sketch.ino", "content": _SOURCE}]
    assert project.compiled_image(document) == (_HEX, "hex")
    document["files"][0]["content"] += "\n// another revision"
    assert project.compiled_image(document) is None

    copy = project.copy_pcb(tmp_path / "copies")
    assert copy is not None and copy != project.pcb
    copied_board = board_path_for(copy)
    baseline = copied_board.read_bytes()
    assert copied_board.with_suffix(".kicad_dru").read_text(encoding="utf-8") == "(version 1)\n"
    copied_board.write_bytes(b"learner's board")
    assert project.pcb is not None and board_path_for(project.pcb).read_bytes() == baseline
    assert project.copy_pcb(tmp_path / "copies") != copy


@pytest.mark.parametrize("unsafe_path", ["../outside.json", "schematics/../../outside.json", "C:/unrelated.json"])
def test_invalid_workspace_path_does_not_enter_the_examples_menu(tmp_path, unsafe_path):
    root = _example_directory(tmp_path)
    manifest = root / "example.json"
    content = json.loads(manifest.read_text(encoding="utf-8"))
    content["workspace"] = unsafe_path
    manifest.write_text(json.dumps(content), encoding="utf-8")
    projects, issues = available_examples(root.parent)
    assert "classroom-blink" not in {project.identifier for project in projects}
    assert len(issues) == 1 and "Classroom Blink" in issues[0]


def test_open_bundled_example_offers_code_run_and_links_a_writable_board(qtbot, tmp_path, monkeypatch):
    root = _example_directory(tmp_path)
    monkeypatch.setattr(main_window, "available_examples", lambda: available_examples(root.parent))
    workspace = main_window.MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(workspace, before_close_func=lambda window: setattr(window, "dirty", False))
    examples = workspace.findChild(QMenu, "examples-menu")
    basics = next(action.menu() for action in examples.actions() if action.text() == "01.Basics")
    next(action for action in basics.actions() if action.data() == "classroom-blink").trigger()

    assert workspace.file_path is None and workspace.dirty
    assert workspace.code.files()[0]["content"] == _SOURCE
    assert len(workspace.project["components"]) > 1
    board = workspace._linked_pcb
    assert board.is_relative_to(workspace.data_dir)

    loads, builds = [], []
    monkeypatch.setattr(workspace, "_load_image", lambda *args, **kwargs: loads.append((args, kwargs)))
    monkeypatch.setattr(workspace, "build_code", builds.append)
    workspace.run_code()
    assert loads and loads[0][0][:3] == (_HEX, "hex", "code") and loads[0][1]["auto_start"]
    resistor = deepcopy(next(part for part in workspace.project["components"] if part["kind"] == "resistor"))
    resistor["properties"]["resistanceOhms"] = 270
    workspace._edit_component(resistor)
    workspace.run_code()
    assert len(loads) == 2 and loads[0][1]["key"] != loads[1][1]["key"]
    workspace.code.editors["sketch.ino"].setPlainText(_SOURCE + "\n// lesson edit")
    workspace.run_code()
    assert builds == [True]

    saved = tmp_path / "learner.sml"
    assert workspace.save_to(saved)
    assert load_document(saved, workspace.registry)["files"][0]["content"].endswith("// lesson edit")
    assert workspace.open_path(saved, confirm=False) and workspace._linked_pcb == board
    selected = []
    with monkeypatch.context() as scope:
        scope.setattr(workspace, "_open_pcb_workspace", lambda: None)
        scope.setattr(workspace, "_pcb_workspace", SimpleNamespace(
            update_or_create_from_simulation=lambda target, *, discover_existing: selected.append((target, discover_existing))
        ))
        workspace._create_pcb_from_simulation()
    assert selected == [(board, False)]
