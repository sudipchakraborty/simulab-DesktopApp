"""@brief Persist local component-to-footprint defaults independent of circuit and PCB files."""

from collections.abc import Iterable
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from ..footprints import load_footprint
from .project import FootprintBinding, footprint_binding_error


_KIND = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_SIDECAR = re.compile(r"[a-f0-9]{64}\.json")
_KI_CAD_ID = re.compile(r"[^\\/:]+:[^\\/:]+")
_NATIVE_SUFFIX = ".simulab-footprint.json"
_LOCAL_SUFFIXES = (_NATIVE_SUFFIX, ".kicad_mod")
_MAX_BYTES = 2_000_000


def _assignment_name(kind: str) -> str:
    if not isinstance(kind, str) or not _KIND.fullmatch(kind) or kind in (".", ".."):
        raise ValueError("Invalid component kind for a saved footprint assignment.")
    # Hashing avoids platform-reserved filenames and preserves case-sensitive plugin kinds.
    return sha256(kind.encode("ascii")).hexdigest() + ".json"


def _read_assignment(path: Path) -> tuple[str, FootprintBinding]:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("The saved footprint assignment is too large.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("The saved footprint assignment must be valid UTF-8 JSON.") from error
    if (not isinstance(data, dict) or data.keys() != {"schemaVersion", "kind", "source", "pins"}
            or type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1
            or _assignment_name(data["kind"]) != path.name or not isinstance(data["pins"], dict)
            or any(not isinstance(pads, list) for pads in data["pins"].values())):
        raise ValueError("Invalid saved footprint assignment fields.")
    binding = FootprintBinding(data["source"], {pin: tuple(pads) for pin, pads in data["pins"].items()})
    error = footprint_binding_error(binding)
    if error or not binding.source:
        raise ValueError(error or "Choose an associated footprint.")
    return data["kind"], binding


def _verify_assignment(kind: str, binding: FootprintBinding, pin_ids: Iterable[str],
                       pad_numbers: Iterable[str] | None) -> FootprintBinding:
    error = footprint_binding_error(binding)
    if error or not binding.source or binding.excluded:
        raise ValueError(error or "Choose an associated footprint.")
    source = binding.source.strip()
    native = source.casefold().endswith(_NATIVE_SUFFIX)
    if source.casefold().endswith(_LOCAL_SUFFIXES):
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"The footprint file does not exist: {path}")
        source = str(path)
        if native:
            footprint = load_footprint(path)
            if footprint.component_kind != kind:
                raise ValueError(f"The footprint is for component kind '{footprint.component_kind}', expected '{kind}'.")
            pad_numbers = [pad.number for pad in footprint.pads if pad.kind != "mounting_hole"]
    elif not _KI_CAD_ID.fullmatch(source) or any(piece in (".", "..") for piece in source.split(":")):
        raise ValueError("Use a KiCad Library:Footprint ID or a local footprint file.")
    if pad_numbers is None:
        raise ValueError("Read the physical pad numbers before saving this assignment.")
    unknown_pins = binding.pins.keys() - set(pin_ids)
    if unknown_pins:
        raise ValueError(f"Unknown simulator pins: {', '.join(sorted(unknown_pins))}.")
    mapped = [pad for pads in binding.pins.values() for pad in pads]
    unknown_pads = set(mapped) - set(pad_numbers)
    if unknown_pads:
        raise ValueError(f"Pads absent from the footprint: {', '.join(sorted(unknown_pads))}.")
    if native and len(mapped) != len(set(mapped)):
        raise ValueError("A native footprint pad cannot map to multiple simulator pins.")
    verified = FootprintBinding(source, dict(binding.pins))
    error = footprint_binding_error(verified)
    if error:
        raise ValueError(error)
    return verified


def encode_footprint_assignment(kind: str, binding: FootprintBinding) -> tuple[str, bytes]:
    """@brief Encode a validated binding as a sidecar with its canonical filename.
    @param kind Component currently associated with the physical package.
    @param binding Verified pin mapping and local source or library reference.
    @return Filename and UTF-8 sidecar payload.
    """
    name = _assignment_name(kind)
    error = footprint_binding_error(binding)
    if error or not binding.source or binding.excluded:
        raise ValueError(error or "Choose an associated footprint.")
    raw = (json.dumps({"schemaVersion": 1, "kind": kind, "source": binding.source, "pins": binding.pins},
                      ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(raw) > _MAX_BYTES:
        raise ValueError("The footprint assignment exceeds the maximum file size.")
    return name, raw


class ComponentFootprintAssignments:
    """@brief Store versioned local package choices per component kind.
    @param directory Host-owned application data directory for assignment sidecars.
    """

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def get(self, kind: str) -> FootprintBinding | None:
        """@brief Read the current package and pad mapping for a specific component kind.
        @param kind Registered simulator component kind.
        @return Saved binding, or None when no local default was chosen.
        """
        path = self.directory / _assignment_name(kind)
        try:
            return _read_assignment(path)[1]
        except FileNotFoundError:
            return None

    def bindings(self, kinds: Iterable[str] | None = None) -> dict[str, FootprintBinding]:
        """@brief Read a detached snapshot of saved defaults.
        @param kinds Optional collection of relevant kinds. By default all saved kinds are read.
        @return A mapping usable by the PCB planner.
        """
        if kinds is not None:
            return {kind: binding for kind in set(kinds) if (binding := self.get(kind)) is not None}
        result = {}
        for path in self.directory.glob("*.json"):
            if _SIDECAR.fullmatch(path.name):
                kind, binding = _read_assignment(path)
                result[kind] = binding
        return result

    def save(self, kind: str, binding: FootprintBinding, *, pin_ids: Iterable[str],
             pad_numbers: Iterable[str] | None = None) -> None:
        """@brief Validate and atomically replace the local association for one component kind.
        @param kind Registered simulator component kind.
        @param binding Physical package source and explicit, possibly partial, pin-to-pad mapping.
        @param pin_ids Current physical simulator terminals for the kind.
        @param pad_numbers Numbered electrical pads from a validated KiCad footprint. Native files are inspected directly.
        """
        binding = _verify_assignment(kind, binding, pin_ids, pad_numbers)
        name, raw = encode_footprint_assignment(kind, binding)
        path = self.directory / name
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{path.stem}.", suffix=".tmp",
                                             dir=self.directory, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
