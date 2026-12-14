"""@brief Describe physical model parameters shared by the desktop editors."""

import json
from math import isfinite

from ..paths import resource_path
from .capacitors import CAPACITANCE_BOUNDS_NF, CAPACITANCE_PROPERTY


LED_PARAMETERS = json.loads(resource_path("led-behavior.json").read_text(encoding="utf-8"))
LED_DEFAULTS = {name: default for name, (default, _min, _max) in LED_PARAMETERS.items()}
RGB_LED_KIND = "rgb-led-common-cathode"
LED_CHANNEL_LABELS = {"LED": "LED light", "R": "Red", "G": "Green", "B": "Blue"}
_DIE_VOLTAGE_FIELDS = {channel: f"{LED_CHANNEL_LABELS[channel].lower()}ForwardVoltageV" for channel in "RGB"}
_DIE_VOLTAGE_LABELS = {key: LED_CHANNEL_LABELS[channel] for channel, key in _DIE_VOLTAGE_FIELDS.items()}
_SHARED_DIE_PARAMETERS = {
    "forwardResistanceOhms": LED_PARAMETERS["forwardResistanceOhms"],
    "minimumVisibleCurrentMa": LED_PARAMETERS["minimumVisibleCurrentMa"],
}
PHOTORESISTOR_KIND = "ldr"
ILLUMINANCE_PROPERTY = "illuminanceLux"
_PHOTORESISTOR_PROFILE = json.loads(resource_path("photoresistor-model.json").read_text(encoding="utf-8"))
ILLUMINANCE_BOUNDS = (0, _PHOTORESISTOR_PROFILE["maximumIlluminanceLux"])

_LABELS = {
    "address": "I²C address",
    "epoch": "Initial clock time (ISO 8601)",
    "variant": "Logic-family variant",
    "ratedVoltage": "Rated voltage (V)",
    "ratedRpm": "Rated speed (rpm)",
    "windingInductanceH": "Winding inductance (H)",
    "resistance": "Winding resistance (Ω)",
    "resistanceOhms": "Resistance (Ω)",
    "wiperPercent": "Wiper position (%)",
    "accelerationXG": "X acceleration (g)",
    "accelerationYG": "Y acceleration (g)",
    "accelerationZG": "Z acceleration (g)",
    "distanceCm": "Target distance (cm)",
    "knockVoltage": "Knock peak (V)",
    CAPACITANCE_PROPERTY: "Capacitance (nF)",
    "inertia": "Rotor inertia (kg·m²)",
    "load": "Load damping",
    "stalled": "Simulate a stalled shaft",
    "count": "Pixel count",
    "brightness": "Brightness fraction",
    "activeLow": "Active-low control",
    "logic3v3": "3.3 V logic",
    "delayUs": "Switching delay (µs)",
    "ratingV": "Contact voltage rating (V)",
    "ratingA": "Contact current rating (A)",
    "maxCurrentA": "Current rating (A)",
    "rangeV": "Voltage range (V)",
    "rangeA": "Current range (A)",
    "shuntOhms": "Shunt resistance (Ω)",
    "rawValue": "Channel A reading (counts)",
    "rawValueB": "Channel B reading (counts)",
    "rateHz": "Sampling rate (Hz)",
    "temperatureC": "Temperature (°C)",
    ILLUMINANCE_PROPERTY: "Illuminance (lux)",
    "humidityPct": "Relative humidity (%)",
    "stepsPerTurn": "Steps per revolution",
    "maxStepHz": "Maximum step rate (Hz)",
    "minAngle": "Minimum angle (°)",
    "maxAngle": "Maximum angle (°)",
    "speedDegS": "Speed (°/s)",
    "pressed": "Initial closed state",
    "link1Mm": "First link length (mm)",
    "link2Mm": "Second link length (mm)",
    "speedMps": "Speed (m/s)",
    "trackM": "Track width (m)",
    "channel": "Optical channel",
    "xM": "Optical X position (m)",
    "yM": "Optical Y position (m)",
    "rangeM": "Optical range (m)",
    "blocked": "Start with beam blocked",
    "clockHz": "Clock speed (Hz)",
    "memoryVariant": "Memory variant",
    "boardRevision": "Board revision",
    "color": "Emitted light color (#RRGGBB)",
    "keys": "Initially pressed keys",
    "toneHz": "Tone frequency (Hz)",
    "amplitude": "Amplitude fraction",
    "impedanceOhms": "Speaker impedance (Ω)",
    "voltage": "Output voltage (V)",
    "forwardVoltageV": "LED forward voltage (V)",
    **{key: f"{color} die forward voltage (V)" for key, color in _DIE_VOLTAGE_LABELS.items()},
    "forwardResistanceOhms": "LED forward resistance (Ω)",
    "minimumVisibleCurrentMa": "Minimum visible current (mA)",
}

_HELP = {
    CAPACITANCE_PROPERTY: "Nominal capacitance in nanofarads. The runtime evaluates the component as open at DC steady state.",
    "forwardVoltageV": "Voltage offset of the piecewise-linear LED model. Below this anode-to-cathode voltage, the LED does not conduct.",
    "forwardResistanceOhms": "Internal slope resistance once the LED is conducting. Use an external current-limiting resistor in the circuit as needed.",
    "minimumVisibleCurrentMa": "The symbol lights at this forward current. Changing this threshold does not change the electrical current.",
    "color": "Color of the light when the LED is on. The Appearance tab controls the symbol itself.",
    "voltage": "Fixed DC potential between the POS and NEG terminals.",
    "wiperPercent": "Position along the resistance from terminal 1 to terminal 3.",
    ILLUMINANCE_PROPERTY: "Incident light on the photoresistor. Higher values lower its resistance. Set 0 lux for darkness.",
    "activeLow": "Energize the relay driver when its control input is low.",
    "logic3v3": "Use the relay model's lower logic-high threshold for 3.3 V controls.",
    "rateHz": "Choose 10 or 80 samples per second.",
    "variant": "Choose HC or B for the modeled multiplexer logic family.",
    "address": "7-bit bus address entered as a decimal integer.",
    "stalled": "Hold shaft speed at zero while the motor remains electrically connected.",
    "windingInductanceH": "Approximate winding inductance for a motor with a parallel 1N4007 flyback diode. Zero uses the standard motor model.",
    "load": "Viscous load coefficient used by the motor model. A higher value increases resisting torque at a given speed.",
    "rangeV": "Readings outside the configured voltage range are reported as over range.",
    "rangeA": "Readings outside the configured current range are reported as over range.",
    "impedanceOhms": "Electrical load used by the simulation for the speaker.",
    "memoryVariant": "Used for the published GPIO restrictions of the YD board's memory profile.",
}


def parameter_presentation(key: str) -> tuple[str, str]:
    """@brief Return a human-readable label and optional operating description.
    @param key Persisted simulation parameter name.
    @return Label with physical units where applicable and a tooltip string.
    """
    help_key = "forwardVoltageV" if key in _DIE_VOLTAGE_LABELS else key
    return _LABELS.get(key, key), _HELP.get(help_key, "")


def led_channels(definition: dict, *, kind: str | None = None) -> tuple[str, ...]:
    """@brief Return the artwork channels supported by an electrical LED model.
    @param definition Model or variant definition with optional per-channel junctions.
    @param kind Catalogue ID when the definition does not carry its own kind.
    @return Channel IDs in UI order, or an empty tuple for other components.
    """
    model = definition.get("engineKind", kind or definition.get("kind"))
    if model == "led":
        return ("LED",)
    junctions = definition.get("ledJunctions")
    if isinstance(junctions, dict):
        return tuple(channel for channel in _DIE_VOLTAGE_FIELDS if channel in junctions)
    return tuple(_DIE_VOLTAGE_FIELDS) if model == RGB_LED_KIND else ()


def led_parameter_bounds(key: str) -> tuple[float, float] | None:
    """@brief Return the common LED numeric bounds, including each die's forward voltage.
    @param key Scalar property name.
    @return Inclusive minimum and maximum, or None for other properties.
    """
    limits = LED_PARAMETERS.get("forwardVoltageV" if key in _DIE_VOLTAGE_LABELS else key)
    return (limits[1], limits[2]) if limits is not None else None


def parameter_bounds(key: str) -> tuple[float, float] | None:
    """@brief Return the physical limits for a bounded editor parameter.
    @param key Saved scalar property name.
    @return Inclusive minimum and maximum, or None for unbounded editor fields.
    """
    if key == ILLUMINANCE_PROPERTY:
        return ILLUMINANCE_BOUNDS
    if key == CAPACITANCE_PROPERTY:
        return CAPACITANCE_BOUNDS_NF
    if key == "wiperPercent":
        return (0, 100)
    if key == "distanceCm":
        return (3, 300)
    if key == "knockVoltage":
        return (0.05, 4.9)
    return led_parameter_bounds(key)


def validate_led_parameters(values: dict) -> None:
    """@brief Validate explicitly configured LED operating parameters.
    @param values Saved or edited properties. Missing fields retain legacy defaults.
    """
    _validate_led_parameters(values, LED_PARAMETERS)


def validate_rgb_led_parameters(values: dict) -> None:
    """@brief Validate independent forward drops and shared per-die RGB parameters.
    @param values Saved or edited values by property name. Missing fields retain their catalog defaults.
    """
    validate_model_led_parameters(values, {}, kind=RGB_LED_KIND)


def validate_model_led_parameters(values: dict, definition: dict, *, kind: str | None = None) -> None:
    """@brief Validate the configured dies and shared LED properties supported by a model.
    @param values Saved or edited properties for the component.
    @param definition Model or variant definition with optional per-channel junctions.
    @param kind Catalogue ID when the definition does not carry its own kind.
    """
    channels = led_channels(definition, kind=kind)
    if channels == ("LED",):
        validate_led_parameters(values)
    elif channels:
        per_die = {_DIE_VOLTAGE_FIELDS[channel]: LED_PARAMETERS["forwardVoltageV"] for channel in channels}
        _validate_led_parameters(values, {**per_die, **_SHARED_DIE_PARAMETERS})


def _validate_led_parameters(values: dict, parameter_bounds: dict) -> None:
    for key, (_default, minimum, maximum) in parameter_bounds.items():
        if key not in values:
            continue
        value = values[key]
        if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
            raise ValueError(f"{key} must be a finite number within {minimum:g}..{maximum:g}.")
