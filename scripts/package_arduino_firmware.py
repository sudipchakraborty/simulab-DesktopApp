"""@brief Attach audited AVR builds to their exact source and board in the examples catalog."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from simulab_desktop.core.documents import load_document
from simulab_desktop.core.local_files import write_atomic_bytes, write_atomic_text
from simulab_desktop.core.registry import create_registry


_SOURCE_SUFFIXES = frozenset({".ino", ".pde", ".h", ".hpp", ".c", ".cpp", ".s"})
_TARGETS = {"arduino:avr:uno": ("uno", 32_256),
            "arduino:avr:mega:cpu=atmega2560": ("mega2560", 253_952)}
_ARDUINO_CLI = "1.5.1"
_AVR_PLATFORM = "1.8.8"


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}.")
    return value


def _write_json(path: Path, value: dict) -> None:
    write_atomic_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def _member(folder: Path, relative: str, expected_directory: str) -> Path:
    path = (folder / relative).resolve()
    parent = (folder / expected_directory).resolve()
    if not path.is_relative_to(parent) or path == parent or not parent.is_relative_to(folder.resolve()):
        raise ValueError(f"{relative} is outside the example's {expected_directory} folder.")
    return path


def _package_sources(folder: Path, manifest: dict) -> dict[str, Path]:
    return {logical_name: _member(folder, path, "code")
            for logical_name, path in manifest["code"].items()}


def _source_signature(sources: dict[str, Path]) -> dict:
    raw = {name: path.read_bytes() for name, path in sources.items()}
    texts = {name: data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
             for name, data in raw.items()}
    normalized = json.dumps(texts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {"files": {name: sha256(data).hexdigest() for name, data in raw.items()},
            "sourceSha256": sha256(normalized).hexdigest()}


def capture_sources(source: Path, audit: Path, *, packages: bool, selected: list[str]) -> None:
    """@brief Record source fingerprints for a reproducible compilation audit.
    @param source Installed Arduino examples tree or generated SimuLab package root.
    @param audit Directory where the compile results will be written.
    @param packages Read the logical filenames in each example manifest when true.
    @param selected Optional original project folder names to restrict the capture.
    """
    audit.mkdir(parents=True, exist_ok=True)
    proof_path = audit / "source-pins.json"
    proof = _read_json(proof_path) if proof_path.is_file() else {"projects": {}}
    if packages:
        inputs = {manifest.parent.name: _package_sources(manifest.parent, _read_json(manifest))
                  for manifest in source.glob("*/example.json")}
    else:
        inputs = {sketch.stem: {"sketch.ino" if path == sketch else path.name: path
                                for path in sketch.parent.iterdir()
                                if path.is_file() and path.suffix.casefold() in _SOURCE_SUFFIXES}
                  for sketch in source.rglob("*.ino") if sketch.parent.name == sketch.stem}
    requested = set(selected) if selected else set(inputs)
    for title in sorted(requested):
        if title not in inputs:
            raise ValueError(f"Source for {title} was not found.")
        paths = inputs[title]
        proof["projects"][title] = _source_signature(paths)
    _write_json(proof_path, proof)
    print(f"Captured {len(requested)} input source sets in {proof_path}.")


def _validate_hex(data: bytes, flash_limit: int) -> None:
    address_base = 0
    reached_end = False
    programmed = 0
    for line in data.decode("ascii").splitlines():
        if not line:
            continue
        if reached_end or not line.startswith(":"):
            raise ValueError("Malformed Intel HEX record.")
        record = bytes.fromhex(line[1:])
        if len(record) < 5 or len(record) != record[0] + 5 or sum(record) % 256:
            raise ValueError("Invalid Intel HEX length or checksum.")
        count, high, low, kind = record[:4]
        address = (high << 8) | low
        if kind == 0:
            if address_base + address + count > flash_limit:
                raise ValueError("Firmware programs past the selected board's sketch flash.")
            programmed += count
        elif kind == 1 and count == 0 and address == 0:
            reached_end = True
        elif kind in (2, 4) and count == 2 and address == 0:
            address_base = int.from_bytes(record[4:6], "big") << (4 if kind == 2 else 16)
        else:
            raise ValueError(f"Unsupported Intel HEX record type {kind}.")
    if not reached_end or programmed == 0:
        raise ValueError("Firmware is empty or has no Intel HEX end record.")


def _verified_artifact(folder: Path, manifest: dict, audit: Path, proofs: dict, registry):
    name = folder.name
    result_path = audit / f"{name}.json"
    if not result_path.is_file() or name not in proofs:
        return None
    result = _read_json(result_path)
    if result.get("name") != name or result.get("exitCode") != 0 or result.get("fqbn") not in _TARGETS:
        return None
    board, flash_limit = _TARGETS[result["fqbn"]]
    workspace = load_document(_member(folder, manifest["workspace"], "schematics"), registry)
    signature = _source_signature(_package_sources(folder, manifest))
    proof = proofs[name]
    if (workspace.get("board") != board or signature["sourceSha256"] != proof["sourceSha256"]
            or signature["files"].keys() != proof["files"].keys()):
        return None
    artifact = audit / "binary" / name / f"{name}.ino.hex"
    data = artifact.read_bytes()
    _validate_hex(data, flash_limit)
    return result, board, signature, data


def attach_firmware(audit: Path, examples: Path, *, selected: list[str], dry_run: bool) -> None:
    """@brief Attach only successful audited builds with a matching board and unedited sources.
    @param audit Directory containing the source fingerprints, per-project results, and compiled HEX.
    @param examples Structured example packages to update.
    @param selected Optional original project folder names to restrict attachment.
    @param dry_run Verify the builds without writing firmware or project metadata.
    """
    proofs = _read_json(audit / "source-pins.json")["projects"]
    registry = create_registry()
    attached = 0
    for entry in sorted(examples.glob("*/example.json")):
        folder = entry.parent.resolve()
        manifest = _read_json(entry)
        if manifest.get("availability") != "simulation" or (selected and folder.name not in selected):
            continue
        verified = _verified_artifact(folder, manifest, audit, proofs, registry)
        if verified is None:
            continue
        result, board, signature, data = verified
        firmware = f"code/{folder.name}.hex"
        compiler_version = result.get("compilerVersion", _ARDUINO_CLI)
        platform_version = result.get("platformVersion", _AVR_PLATFORM)
        if not dry_run:
            write_atomic_bytes(_member(folder, firmware, "code"), data)
            _write_json(_member(folder, "documents/firmware-build.json", "documents"), {
                "compiler": {"name": "Arduino CLI", "version": compiler_version,
                             "source": f"https://github.com/arduino/arduino-cli/tree/v{compiler_version}"},
                "platform": {"name": "arduino:avr", "version": platform_version,
                             "sourceAndLicenseNotices": f"https://github.com/arduino/ArduinoCore-avr/tree/{platform_version}",
                             "boardManagerArchive": f"https://downloads.arduino.cc/cores/staging/avr-{platform_version}.tar.bz2",
                             "coreLicenseText": "../../ARDUINO-AVR-LGPL-2.1.txt"},
                "fqbn": result["fqbn"],
                "rebuild": {
                    "preparation": f"Copy the listed build inputs into a folder named {folder.name}. Rename its main sketch to {folder.name}.ino if needed.",
                    "inputs": manifest["code"],
                    "command": f"arduino-cli compile --fqbn {result['fqbn']} /path/to/{folder.name}",
                },
                "sourceSha256": signature["sourceSha256"],
                "sourceFileSha256": signature["files"],
                "compilerInputFileSha256": proofs[folder.name]["files"],
                "firmwareSha256": sha256(data).hexdigest(),
            })
            manifest["firmware"] = {"path": firmware, "board": board, "sourceSha256": signature["sourceSha256"]}
            _write_json(entry, manifest)
        attached += 1
        print(f"{'Verified' if dry_run else 'Attached'} {folder.name} ({board})")
    print(f"{attached} exact-source builds {'verified' if dry_run else 'attached'}.")


def main() -> None:
    """@brief Run the source capture or audited firmware attachment step."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="Record compiler input hashes.")
    capture.add_argument("source", type=Path)
    capture.add_argument("audit", type=Path)
    capture.add_argument("--packages", action="store_true", help="Read structured SimuLab packages as source.")
    capture.add_argument("--project", action="append", default=[])
    package = commands.add_parser("attach", help="Attach verified Arduino binaries to example manifests.")
    package.add_argument("audit", type=Path)
    package.add_argument("examples", type=Path)
    package.add_argument("--project", action="append", default=[])
    package.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "capture":
        capture_sources(args.source, args.audit, packages=args.packages, selected=args.project)
    else:
        attach_firmware(args.audit, args.examples, selected=args.project, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
