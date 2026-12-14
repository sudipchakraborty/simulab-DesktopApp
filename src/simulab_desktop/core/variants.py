"""@brief Native part variants and their projection onto the genuine circuit engine."""

from collections.abc import Callable
from .bench import (BENCH_KINDS, GENERATOR_KIND, GENERATOR_KINDS, PATTERN_PINS, WATTMETER_KIND, WATTMETER_PINS,
                    bench_definitions, validate_generator)


OPTOELECTRONICS = "Optoelectronics"
VARIANT_CATEGORIES = {
    **dict.fromkeys((
        "led", "ws2812", "rgb-led-common-cathode", "led-bicolor-antiparallel",
        "led-bicolor-common-cathode", "led-bicolor-common-anode", "ir-emitter", "ir-detector",
        "lcd1602", "lcd1604", "fnd-common-anode", "fnd-common-cathode", "led-matrix-8x8", "p15-panel", "p10-panel",
    ), OPTOELECTRONICS),
    "relay": "Relays", "electromagnetic-switch": "Relays",
    "switch": "Switches", "tactile-switch": "Switches", "resistor": "Resistors",
}
LED_COLORS = {"red": "#ef6461", "blue": "#4f92f4", "green": "#4ad592", "orange": "#ff9b46"}
CONTACTS = ("COM", "NO", "NC")
COIL = ("COIL_POS", "COIL_NEG")
DPDT_PINS = tuple(f"{pin}{pole}" for pole in (1, 2) for pin in CONTACTS)
CHANGEOVER_SWITCHES = frozenset({"switch-spdt", "switch-dpdt"})
MOMENTARY_SWITCH = "switch-push-to-on"
MAGNETIC_SWITCH = "magnetic-proximity-switch"
N16R8_KIND = "yd-esp32-s3-n16r8"
GROUPED_N16R8_KIND = "yd-esp32-s3-n16r8-grouped"
SWITCH_VARIANTS = CHANGEOVER_SWITCHES | {"switch-spst", MOMENTARY_SWITCH, "switch-toggle", MAGNETIC_SWITCH}
DPDT_COIL_RESISTANCE_MAX = 50_000
DC_SUPPLY_BOUNDS = (.1, 24)

_PORTABLE_ALIASES = {
    **{f"led-{color}": "led" for color in LED_COLORS},
    "resistor-rectangle": "resistor", "resistor-zigzag": "resistor",
    "switch-spst": "switch", MOMENTARY_SWITCH: "switch", "switch-toggle": "switch", MAGNETIC_SWITCH: "switch",
    "relay-spdt": "electromagnetic-switch", "relay-spst-12v": "electromagnetic-switch",
    N16R8_KIND: "yd-esp32-s3", GROUPED_N16R8_KIND: "yd-esp32-s3",
}
_NATIVE_ONLY = CHANGEOVER_SWITCHES | {"relay-dpdt", "dc-supply"} | BENCH_KINDS
NATIVE_VARIANT_KINDS = frozenset(_PORTABLE_ALIASES) | _NATIVE_ONLY


def catalog_category(category: str) -> str:
    """@brief Resolve legacy optoelectronics names to a common catalog heading.
    @param category Category from a registered component definition.
    @return Displayed category shared by the canvas and authoring selectors.
    """
    return OPTOELECTRONICS if category.casefold() in ("leds", OPTOELECTRONICS.casefold()) else category


def variant_definitions(get_definition: Callable[[str], dict]) -> dict[str, dict]:
    """@brief Create catalogue entries from isolated copies of existing models.
    @param get_definition Registry lookup returning detached component definitions.
    @return Definitions keyed by stable native kind.
    """
    from ..components.yd_esp32_s3 import yd_esp32_s3_n16r8_definition
    from ..components.yd_esp32_s3_grouped import grouped_n16r8_definition

    n16r8 = yd_esp32_s3_n16r8_definition(get_definition("yd-esp32-s3"))
    definitions = {N16R8_KIND: n16r8, GROUPED_N16R8_KIND: grouped_n16r8_definition(n16r8)}

    def variant(kind, model, name, description, defaults=None, pins=None):
        definition = get_definition(model)
        definition.update(kind=kind, name=name, description=description,
                          category=VARIANT_CATEGORIES[model], engineKind=model)
        if defaults is not None:
            definition["defaultProperties"] = defaults
        if pins is not None:
            definition["pins"] = [{"id": pin, "electricalType": "bidirectional"} for pin in pins]
        definitions[kind] = definition

    for name, color in LED_COLORS.items():
        variant(f"led-{name}", "led", f"{name.title()} LED",
                "Polarized indicator with anode A and cathode K.", {**get_definition("led")["defaultProperties"], "color": color})
    variant("resistor-rectangle", "resistor", "Resistor (rectangle)",
            "Linear resistor with the IEC rectangle symbol.", {"resistanceOhms": 220.0})
    variant("resistor-zigzag", "resistor", "Resistor (zigzag)",
            "Linear resistor with the zigzag symbol.", {"resistanceOhms": 220.0})
    variant("switch-spst", "switch", "SPST switch", "A latching, normally open single-pole contact.")
    variant("switch-toggle", "switch", "Toggle switch", "A two-position latching single-pole contact.")
    variant(MOMENTARY_SWITCH, "switch", "Push-to-on switch", "A normally open momentary push button.")
    variant(MAGNETIC_SWITCH, "switch", "Magnetic proximity switch",
            "Normally open reed contact. A nearby magnet closes the two terminals.")
    definitions[MAGNETIC_SWITCH]["designatorPrefix"] = "SW"
    variant("switch-spdt", "switch", "SPDT switch", "One latching changeover contact.", pins=CONTACTS)
    variant("switch-dpdt", "switch", "DPDT switch", "Two isolated changeover contacts with one actuator.", pins=DPDT_PINS)
    variant("relay-spdt", "electromagnetic-switch", "SPDT relay (5 V)",
            "5 V bare coil with an isolated changeover contact. Use a powered driver for MCU control.",
            {"ratedVoltage": 5, "resistanceOhms": 70, "delayUs": 10_000})
    variant("relay-dpdt", "electromagnetic-switch", "DPDT relay (5 V)",
            "5 V bare coil with two isolated changeover contacts. Use a powered driver for MCU control.",
            {"ratedVoltage": 5, "resistanceOhms": 50, "delayUs": 10_000}, (*COIL, *DPDT_PINS))
    variant("relay-spst-12v", "electromagnetic-switch", "SPST relay (12 V)",
            "12 V bare coil with one isolated, normally open contact. Use a powered driver for MCU control.",
            {"ratedVoltage": 12, "resistanceOhms": 400, "delayUs": 10_000}, (*COIL, "COM", "NO"))
    definitions["dc-supply"] = {
        "name": "DC supply", "category": "Power",
        "description": "Ideal DC source with ground-referenced NEG, for powering circuits such as the 12 V relay.",
        "pins": [{"id": "POS", "electricalType": "power"}, {"id": "NEG", "electricalType": "ground"}],
        "defaultProperties": {"voltage": 12.0},
    }
    return {**definitions, **bench_definitions()}


def portable_variants(project: dict, get_definition: Callable[[str], dict]) -> None:
    """@brief Convert compatible variants and reject desktop-only electrical models.
    @param project Detached project to convert in place.
    @param get_definition Registry definition lookup used for diagnostic names.
    """
    unsupported = dict.fromkeys(c["kind"] for c in project["components"] if c["kind"] in _NATIVE_ONLY)
    if unsupported:
        names = ", ".join(get_definition(kind)["name"] for kind in unsupported)
        raise ValueError(f"Browser export cannot represent these desktop devices: {names}. Save them in a SimuLab workspace.")
    for component in project["components"]:
        component["kind"] = _PORTABLE_ALIASES.get(component["kind"], component["kind"])


def project_runtime_variants(project: dict) -> None:
    """@brief Map native devices onto real engine branches using stable endpoint rewrites.
    @param project Detached project to rewrite in place before ordinary alias mapping.
    """
    parts, wires = project["components"], project["wires"]
    if not any(part["kind"] in _NATIVE_ONLY or part["kind"] == "relay-spst-12v" for part in parts):
        return
    part_id = _alloc_id("desktop-part", {part["id"] for part in parts})
    wire_id = _alloc_id("desktop-link", {wire["id"] for wire in wires})
    desktop, extra_parts, extra_wires, endpoints = [], [], [], {}

    def leaf(part, kind, identity, properties):
        return {**part, "kind": kind, "id": identity, "properties": properties}

    def link(part_a, pin_a, part_b, pin_b):
        extra_wires.append({"id": wire_id(), "from": {"componentId": part_a, "pinId": pin_a},
                            "to": {"componentId": part_b, "pinId": pin_b}, "color": "#606060", "label": ""})

    for part in parts:
        kind, identity, properties = part["kind"], part["id"], part["properties"]
        if kind in CHANGEOVER_SWITCHES:
            pressed = properties.get("pressed", False)
            paths = []
            for index, suffix in enumerate(("1", "2") if kind == "switch-dpdt" else ("",)):
                make_id = part_id() if index else identity
                break_id = part_id()
                make = leaf(part, "switch", make_id, {"pressed": pressed})
                if not index:
                    part.update(make)
                else:
                    extra_parts.append(make)
                extra_parts.append(leaf(part, "switch", break_id, {"pressed": not pressed}))
                endpoints[(identity, f"COM{suffix}")] = (make_id, "1")
                endpoints[(identity, f"NO{suffix}")] = (make_id, "2")
                endpoints[(identity, f"NC{suffix}")] = (break_id, "2")
                link(make_id, "1", break_id, "1")
                paths.append({"make": make_id, "break": break_id})
            desktop.append({"id": identity, "kind": "changeover-switch", "paths": paths})
        elif kind == "relay-dpdt":
            follower = part_id()
            # Both branches see the same coil voltage and change time. Their
            # parallel resistance and summed current equal one physical coil.
            coil = {**properties, "resistanceOhms": 2 * properties.get("resistanceOhms", 50)}
            part.update(leaf(part, "electromagnetic-switch", identity, coil))
            extra_parts.append(leaf(part, "electromagnetic-switch", follower, dict(coil)))
            for pin in COIL:
                link(identity, pin, follower, pin)
            for pin in CONTACTS:
                endpoints[(identity, f"{pin}1")] = (identity, pin)
                endpoints[(identity, f"{pin}2")] = (follower, pin)
            desktop.append({"id": identity, "kind": kind, "follower": follower})
        elif kind == "relay-spst-12v":
            part["kind"] = "electromagnetic-switch"
            desktop.append({"id": identity, "kind": kind})
        elif kind == "dc-supply":
            negative = part_id()
            part.update(leaf(part, "junction", identity, {}))
            extra_parts.append(leaf(part, "junction", negative, {}))
            endpoints[(identity, "POS")] = (identity, "J")
            endpoints[(identity, "NEG")] = (negative, "J")
            desktop.append({"id": identity, "kind": kind, "negative": negative, "voltage": properties.get("voltage", 12)})
        elif kind == WATTMETER_KIND:
            probe = part_id()
            part.update(leaf(part, "ammeter", identity, {"shuntOhms": 0.1, "rangeA": 10}))
            extra_parts.append(leaf(part, "voltmeter", probe, {"rangeV": 60}))
            for pin, target in zip(WATTMETER_PINS, ((probe, "POS"), (probe, "NEG"), (identity, "POS"), (identity, "NEG"))):
                endpoints[(identity, pin)] = target
            desktop.append({"id": identity, "kind": kind, "voltageProbe": probe})
        elif kind in BENCH_KINDS:
            second = part_id()
            part.update(leaf(part, "junction", identity, {}))
            extra_parts.append(leaf(part, "junction", second, {}))
            if kind in GENERATOR_KINDS:
                parameters = dict(properties)
                validate_generator(parameters, kind)
                outputs = (identity,)
                pins = ("OUT",) if kind == GENERATOR_KIND else PATTERN_PINS
                if len(pins) > 1:
                    outputs += tuple(part_id() for _ in pins[1:])
                    extra_parts.extend(leaf(part, "junction", output, {}) for output in outputs[1:])
                for pin, output in zip(pins, outputs):
                    endpoints[(identity, pin)] = (output, "J")
                endpoints[(identity, "GND")] = (second, "J")
                desktop.append({"id": identity, "kind": kind, "negative": second, "parameters": parameters,
                                "outputs": outputs})
            else:
                endpoints[(identity, "CH1")] = (identity, "J")
                endpoints[(identity, "CH2")] = (second, "J")
                desktop.append({"id": identity, "kind": kind, "channels": [identity, second]})

    for wire in wires:
        for key in ("from", "to"):
            endpoint = wire[key]
            mapped = endpoints.get((endpoint["componentId"], endpoint["pinId"]))
            if mapped:
                endpoint["componentId"], endpoint["pinId"] = mapped
    wires.extend(extra_wires)
    parts.extend(extra_parts)
    if len(parts) > 1_000 or len(wires) > 5_000:
        raise ValueError("The circuit exceeds engine component or wire limits after expanding desktop devices.")
    project["desktopDevices"] = desktop


def _alloc_id(prefix: str, used: set[str]):
    counter = 0

    def allocate():
        nonlocal counter
        while True:
            counter += 1
            identity = f"{prefix}-{counter}"
            if identity not in used:
                return identity

    return allocate
