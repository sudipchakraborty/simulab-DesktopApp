"""@brief Convert detached KiCad symbol assets to editable SimuLab components."""

from hashlib import sha256
from dataclasses import replace
import re

from .design import ComponentDesign, KiCadPinPresentation, PinDesign, make_component_design


def _single_line(value: str, limit: int) -> str:
    return " ".join("".join(character if character.isprintable() else " " for character in value).split())[:limit]


def _pin_id(number: str) -> str:
    if re.fullmatch(r"[\w.-]{1,100}", number, re.ASCII):
        return number
    return "pad-" + sha256(number.encode("utf-8")).hexdigest()[:16]


def kicad_symbol_design(symbol, kind: str = "kicad-preview") -> ComponentDesign:
    """@brief Build an editable, schematic/PCB-only draft from a parsed KiCad symbol.
    @param symbol Detached asset with artwork, footprint association and native terminal geometry.
    @param kind Host-assigned unique component identifier, independent of the original file path.
    @return Native draft preserving exact pin positions and physical package numbers.
    """
    pins = tuple(PinDesign(
        _pin_id(pin.number), _single_line(pin.name, 48) or _single_line(pin.number, 48), pin.side,
        kicad=KiCadPinPresentation(pin.pad_numbers, pin.electrical_type, pin.point, pin.inner_point,
                                   pin.show_name, pin.show_number),
    ) for pin in symbol.pins)
    prefix = re.match(r"[A-Z]{1,8}", symbol.reference.lstrip("#").upper())
    return ComponentDesign(
        kind=kind, model="", name=_single_line(symbol.name, 80), pins=pins, properties={}, category="KiCad",
        description=_single_line(symbol.description, 500), width=symbol.width, height=symbol.height, shape="none",
        artwork=symbol.artwork, kicad_footprint=symbol.footprint.strip(), kicad_reference=prefix[0] if prefix else "",
        kicad_on_board=symbol.on_board,
    )


def bind_kicad_model(design: ComponentDesign, model: str, model_definition: dict,
                     pin_map: dict[str, str], *, shared_terminals: bool = False) -> ComponentDesign:
    """@brief Give a KiCad drawing the genuine behavior of an explicit SimuLab model.
    @param design New schematic draft with original KiCad geometry and physical pad numbers.
    @param model Built-in model selected for this new component.
    @param model_definition Detached definition supplied by the host registry.
    @param pin_map Complete mapping from the KiCad terminals to model pin IDs.
    @param shared_terminals Retain distinct physical terminals that share the same model pin.
    @return Modeled draft with stable model IDs and the same physical pin metadata.
    """
    kicad_pins = [pin for pin in design.pins if not pin.schematic_only]
    if design.model or any(pin.kicad is None for pin in kicad_pins):
        raise ValueError("Choose a KiCad drawing without a simulation model.")
    model_pins = {pin["id"] for pin in model_definition["pins"]}
    if (pin_map.keys() != {pin.pin_id for pin in kicad_pins} or set(pin_map.values()) != model_pins
            or (not shared_terminals and len(pin_map) != len(model_pins))):
        raise ValueError("Map all KiCad terminals to every simulation pin.")
    seed = make_component_design(design.kind, model, model_definition)
    if shared_terminals:
        pins = tuple(pin if pin.schematic_only else replace(pin, model_pin_id=pin_map[pin.pin_id]) for pin in design.pins)
    else:
        pins = tuple(pin if pin.schematic_only else replace(pin, pin_id=pin_map[pin.pin_id]) for pin in design.pins)
    return replace(design, model=model, properties=seed.properties, pins=pins)
