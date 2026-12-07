"""@brief Circuit definitions and endpoint bindings for desktop lab instruments."""

from math import isfinite

SCOPE_KIND = "oscilloscope"
GENERATOR_KIND = "signal-generator"
PATTERN_KIND = "pattern-generator"
WATTMETER_KIND = "wattmeter"
GENERATOR_KINDS = frozenset((GENERATOR_KIND, PATTERN_KIND))
BENCH_KINDS = GENERATOR_KINDS | {SCOPE_KIND, WATTMETER_KIND}
WATTMETER_PINS = ("V_POS", "V_NEG", "I_POS", "I_NEG")
SHAPES = ("square", "sine", "triangle", "sawtooth")
GENERATOR_DEFAULTS = {"waveform": "square", "frequencyHz": 1000.0, "amplitudeVpp": 5.0,
                      "offsetV": 2.5, "dutyPercent": 50.0}
PATTERN_DEFAULTS = {"pattern": "00 55 AA FF", "frequencyHz": 1000.0, "logicHighV": 5.0}
PATTERN_PINS = tuple(f"D{index}" for index in range(8))
GENERATOR_PARAMETERS = {
    "frequencyHz": ("Frequency (Hz)", 1, 100_000),
    "amplitudeVpp": ("Amplitude (Vpp)", 0, 24),
    "offsetV": ("DC offset (V)", -12, 12),
    "dutyPercent": ("Square duty cycle (%)", 1, 99),
    "logicHighV": ("Logic high (V)", 0.1, 12),
}


def bench_definitions() -> dict:
    """@brief Return fresh simulation-only definitions for registration."""
    artwork = {
        SCOPE_KIND: ((.19, .62), (.31, .62), (.39, .33), (.51, .69), (.63, .4), (.81, .4)),
        GENERATOR_KIND: ((.19, .59), (.32, .38), (.44, .38), (.56, .62), (.68, .62), (.81, .41)),
        PATTERN_KIND: ((.19, .68), (.34, .68), (.34, .34), (.51, .34), (.51, .68), (.65, .68), (.65, .34), (.81, .34)),
    }
    definitions = {}
    for kind, title, description, pins in (
        (SCOPE_KIND, "Oscilloscope", "Wire CH1 and CH2 to signal nets. Voltages use the circuit ground.",
         (("CH1", "analog-input"), ("CH2", "analog-input"))),
        (GENERATOR_KIND, "Signal Generator", "Ideal ground-referenced waveform source. Configure it in the Inspector.",
         (("OUT", "power"), ("GND", "ground"))),
        (PATTERN_KIND, "Pattern Generator",
         "Repeats hexadecimal bytes on D0–D7 at the Inspector's step rate. D0 is the least significant bit.",
         (*((pin, "power") for pin in PATTERN_PINS), ("GND", "ground"))),
    ):
        definitions[kind] = {
            "name": title, "category": "Instruments", "description": description,
            "kicadOnBoard": False,
            "pins": [{"id": pin, "side": "left" if kind == SCOPE_KIND else "right",
                      "electricalType": role, "edgePosition": 20 + 8.6 * index if kind == PATTERN_KIND else 48 + 29 * index}
                     for index, (pin, role) in enumerate(pins)],
            "defaultProperties": dict(PATTERN_DEFAULTS if kind == PATTERN_KIND else GENERATOR_DEFAULTS)
                                 if kind in GENERATOR_KINDS else {},
            "symbol": {"width": 148, "height": 250 if kind == PATTERN_KIND else 116,
                       "shape": "rectangle", "leadLength": 12,
                       "bodyColor": "#1d2c3a", "textColor": "#d9e9ef",
                       "artwork": [{"kind": "polyline", "width": 2.4, "stroke": "#76cfb9",
                                    "points": [(x, .48 + y / 2) for x, y in artwork[kind]]}]},
        }
    definitions[WATTMETER_KIND] = {
        "name": "DC Wattmeter", "category": "Instruments", "kicadOnBoard": False,
        "description": "Connect V_POS and V_NEG across the load and I_POS and I_NEG in series. "
                       "Measures signed instantaneous volts × amps using a 0.1 Ω current shunt.",
        "pins": [{"id": pin, "side": "left" if pin.startswith("V") else "right", "electricalType": "bidirectional"}
                 for pin in WATTMETER_PINS],
        "defaultProperties": {},
        "symbol": {"width": 155, "height": 145, "shape": "rectangle", "leadLength": 12,
                   "bodyColor": "#1d2c3a", "textColor": "#d9e9ef"},
    }
    return definitions


def validate_generator(properties: dict, kind: str = GENERATOR_KIND) -> None:
    """@brief Validate and default saved source settings without changing their physical meaning."""
    defaults = PATTERN_DEFAULTS if kind == PATTERN_KIND else GENERATOR_DEFAULTS
    if kind == PATTERN_KIND:
        pattern = properties.setdefault("pattern", PATTERN_DEFAULTS["pattern"])
        words = pattern.split() if isinstance(pattern, str) else []
        if not 1 <= len(words) <= 256 or any(len(word) != 2 or any(digit not in "0123456789abcdefABCDEF"
                                                                   for digit in word) for word in words):
            raise ValueError("Enter 1 to 256 two-digit hexadecimal bytes separated by spaces.")
        properties["pattern"] = " ".join(word.upper() for word in words)
    elif properties.setdefault("waveform", "square") not in SHAPES:
        raise ValueError("Choose a square, sine, triangle or sawtooth waveform.")
    for field in defaults.keys() & GENERATOR_PARAMETERS.keys():
        label, low, high = GENERATOR_PARAMETERS[field]
        value = properties.setdefault(field, defaults[field])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
            raise ValueError(f"{label} must be between {low:g} and {high:g}.")


def scope_lab(registry):
    """@brief Create the wired 1 kHz teaching circuit and an independently measurable divider."""
    source = registry.create(GENERATOR_KIND, 230, 140)
    scope = registry.create(SCOPE_KIND, 820, 140)
    top = registry.create("resistor", 510, 295)
    bottom = registry.create("resistor", 680, 465)
    bottom["rotation"] = 90
    for part, label in ((source, "1 kHz Generator"), (scope, "Oscilloscope"), (top, "R1"), (bottom, "R2")):
        part["label"] = label
    links = ((source, "OUT", top, "1", "#57a89f", .44), (top, "2", bottom, "1", "#d19054", .48),
             (bottom, "2", source, "GND", "#879bac", .87), (source, "OUT", scope, "CH1", "#57a89f", .5),
             (top, "2", scope, "CH2", "#d19054", .64))
    wires = [{"id": f"lab-wire-{index}", "from": {"componentId": first["id"], "pinId": a},
              "to": {"componentId": second["id"], "pinId": b}, "label": "", "color": color, "routingBias": bias}
             for index, (first, a, second, b, color, bias) in enumerate(links, 1)]
    return [source, top, bottom, scope], wires
