"""@brief Include the repository's canonical teaching packages in the Python wheel."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist


def _example_asset(path: Path) -> bool:
    return (not any(part.startswith(".") or part == "__pycache__" for part in path.parts)
            and path.suffix.casefold() not in {".lock", ".lck", ".kicad_prl", ".pyc", ".pyo", ".pyd"})


class BuildWithExamples(build_py):
    """@brief Keep wheel examples in the existing application resources directory."""

    def run(self):
        """@brief Copy each checked-in example folder to the build tree."""
        super().run()
        if self.editable_mode:
            return
        root = Path(__file__).parent / "examples"
        output = Path(self.build_lib) / "simulab_desktop" / "resources" / "examples"
        for old_file in output.rglob("*"):
            if (old_file.is_file() and old_file.resolve().is_relative_to(output.resolve())
                    and not _example_asset(old_file.relative_to(output))):
                old_file.unlink()
        for guide in root.glob("*"):
            if (guide.is_file() and not guide.is_symlink() and _example_asset(Path(guide.name))
                    and guide.suffix.casefold() in {".md", ".txt", ".pdf"}):
                self.mkpath(str(output))
                self.copy_file(str(guide), str(output / guide.name))
        for manifest in sorted(root.glob("*/example.json")):
            if manifest.parent.resolve().parent != root.resolve() or manifest.is_symlink():
                continue
            for path in manifest.parent.rglob("*"):
                relative = path.relative_to(root)
                if (path.is_file() and not path.is_symlink() and _example_asset(relative)
                        and path.resolve().is_relative_to(manifest.parent.resolve())):
                    destination = output / relative
                    self.mkpath(str(destination.parent))
                    self.copy_file(str(path), str(destination))


class SourceWithExamples(sdist):
    """@brief Exclude transient teaching assets from source archives as well as wheels."""

    def make_release_tree(self, base_dir, files):
        """@brief Filter private KiCad settings, locks and hidden files from the source archive."""
        paths = [(name, Path(name)) for name in files]
        public = [name for name, path in paths
                  if path.parts[0] != "examples" or _example_asset(path.relative_to("examples"))]
        super().make_release_tree(base_dir, public)


setup(cmdclass={"build_py": BuildWithExamples, "sdist": SourceWithExamples})
