"""@brief Native YD-ESP32-S3 N16R8 schematic mapped to the existing ESP32-S3 model."""

from .artwork import SymbolPrimitive, encode_symbol_artwork


_HEADER_MARKINGS = {
    "P1.3": "EN / RST",
    "P2.2": "GPIO43 TX",
    "P2.3": "GPIO44 RX",
    "P2.11": "GPIO37 (PSRAM)",
    "P2.12": "GPIO36 (PSRAM)",
    "P2.13": "GPIO35 (PSRAM)",
    "P2.14": "GPIO0 (BOOT)",
    "P2.16": "GPIO48 (RGB)",
    "P2.19": "GPIO20 USB D+",
    "P2.20": "GPIO19 USB D-",
}
_SERVICE_TERMINALS = {"DEBUG": (30, "Debug (virtual)"), "CONSOLE": (66, "Console (virtual)")}


def yd_esp32_s3_n16r8_definition(model: dict) -> dict:
    """@brief Build the 2022-V1.3 symbol from the genuine YD ESP32-S3 controller model.
    @param model Registered controller definition with VCC-GND Studio P1/P2 identities.
    @return Independent symbol, model alias and N16R8 configuration for the component catalog.
    """
    pins = []
    for pin in model["pins"]:
        identity, label = pin["id"], pin["label"]
        if pin["electricalType"].startswith("virtual-"):
            position, marking = _SERVICE_TERMINALS[identity]
            pins.append({**pin, "side": "bottom", "edgePosition": position, "displayLabel": marking})
            continue
        header, row_text = identity.split(".", 1)
        row = int(row_text)
        left = header == "P1"
        # Pads follow the top-view perimeter from the antenna end of P1.
        pad = str(row if left else 45 - row)
        if label.isdigit():
            label = f"GPIO{label}"
        elif label == "G":
            label = "GND"
        marking = _HEADER_MARKINGS.get(identity, label)
        pins.append({**pin, "side": "left" if left else "right", "edgePosition": 9 + (row - 1) * 3.8,
                     "displayLabel": marking, "padNumber": pad, "padNumbers": (pad,),
                     "showPinName": True, "showPinNumber": True})

    artwork = encode_symbol_artwork((
        SymbolPrimitive("polyline", ((.34, .055), (.34, .008), (.66, .008), (.66, .055))),
        SymbolPrimitive("text", ((.34, .49), (.66, .515)), text="YD-ESP32-S3"),
        SymbolPrimitive("text", ((.43, .53), (.58, .553)), text="N16R8"),
        SymbolPrimitive("rectangle", ((.30, .932), (.43, .975))),
        SymbolPrimitive("text", ((.323, .943), (.408, .965)), text="OTG"),
        SymbolPrimitive("rectangle", ((.66, .932), (.79, .975))),
        SymbolPrimitive("text", ((.683, .943), (.768, .965)), text="COM"),
    ))
    return {
        "name": "YD-ESP32-S3-N16R8 (Simulation + PCB)",
        "category": model["category"],
        "description": "YD-ESP32-S3 2022-V1.3 (V1120) with 44 carrier pads. GPIO35–37 are reserved for octal PSRAM. "
                       "Simulation executes ESP32-S3 firmware using the existing ESP-EMU model.",
        "engineKind": model["kind"],
        "pins": pins,
        "defaultProperties": {**model["defaultProperties"], "memoryVariant": "N16R8", "showPinLabels": True},
        "symbol": {"shape": "rectangle", "width": 460, "height": 580, "bodyColor": "#fcf8f1",
                   "leadLength": 14, "replaceModelGlyph": True, "bodyBounds": (.045, .055, .955, .975),
                   "artwork": artwork},
    }
