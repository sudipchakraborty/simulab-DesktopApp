"""@brief Capacitor symbol variants and nominal values for the shared two-terminal model."""

from copy import deepcopy


CAPACITOR_MODEL = "capacitor"
CAPACITOR_CATEGORY = "Capacitors"
CAPACITANCE_PROPERTY = "capacitanceNf"
CAPACITANCE_BOUNDS_NF = (.001, 1e12)
CERAMIC_104_KIND = "capacitor-104"
ELECTROLYTIC_KIND = "capacitor-electrolytic"


def _stroke(*points):
    return {"kind": "line" if len(points) == 2 else "polyline", "points": points, "width": 2.0}


def _plate(y):
    return _stroke((.18, y), (.82, y))


def _positive_mark():
    return (_stroke((.80, .29), (.94, .29)), _stroke((.87, .23), (.87, .35)))


def _artwork(top, lower, *shapes, polarized=False):
    leads = (_stroke((.5, 0), (.5, top)), _stroke((.5, lower), (.5, 1)))
    return (*leads, *shapes, *(_positive_mark() if polarized else ()))


_NESTED = _artwork(
    .41, .69, _stroke((.33, .54), (.33, .41), (.67, .41), (.67, .54)),
    _stroke((.18, .50), (.18, .69), (.82, .69), (.82, .50)),
)
_BOW = _artwork(
    .43, .59, _plate(.43),
    _stroke((.18, .67), (.24, .641), (.30, .619), (.36, .603), (.43, .593), (.50, .59),
            (.57, .593), (.64, .603), (.70, .619), (.76, .641), (.82, .67)), polarized=True,
)
_POLAR_PLATES = _artwork(.43, .57, _plate(.43), _plate(.57), polarized=True)
_CHAMFERED = _artwork(
    .43, .59, _plate(.43),
    _stroke((.14, .69), (.24, .59), (.76, .59), (.86, .69)), polarized=True,
)
_RECTANGLE = _artwork(
    .42, .69, {"kind": "line", "points": ((.35, .47), (.65, .47)), "width": 8.0},
    _stroke((.19, .54), (.19, .69), (.81, .69), (.81, .54)), polarized=True,
)
# Polar variants share one pin ordering and radial package. Each entry carries only its own glyph.
_ALIASES = {
    CERAMIC_104_KIND: ("Ceramic Capacitor 104", False, ()),
    "capacitor-nonpolar-nested": ("Nonpolar Capacitor (Nested Plates)", False, _NESTED),
    ELECTROLYTIC_KIND: ("Electrolytic Capacitor (Curved Plate)", True, _BOW),
    "capacitor-electrolytic-parallel": ("Electrolytic Capacitor (Parallel Plates)", True, _POLAR_PLATES),
    "capacitor-electrolytic-chamfered": ("Electrolytic Capacitor (Chamfered Plate)", True, _CHAMFERED),
    "capacitor-electrolytic-nested": ("Electrolytic Capacitor (Nested Plates)", True, _RECTANGLE),
}
CAPACITOR_VARIANT_KINDS = frozenset(_ALIASES)
CAPACITOR_FOOTPRINT_ALIASES = {
    CAPACITOR_MODEL: CERAMIC_104_KIND,
    **{kind: ELECTROLYTIC_KIND if polarized else CERAMIC_104_KIND
       for kind, (_, polarized, _) in _ALIASES.items() if kind not in {CERAMIC_104_KIND, ELECTROLYTIC_KIND}},
}


def capacitor_aliases(base: dict) -> dict[str, dict]:
    """@brief Build independent symbols reusing the native open-circuit model and its terminal IDs.
    @param base Standard nonpolar capacitor definition from the host catalogue.
    @return Registered aliases and default values keyed by their schematic type IDs.
    """
    aliases = {}
    for kind, (name, polarized, artwork) in _ALIASES.items():
        definition = deepcopy(base)
        definition.update(name=name, engineKind=CAPACITOR_MODEL)
        if artwork:
            definition["symbol"]["artwork"] = [
                {**shape, "points": [list(point) for point in shape["points"]]} for shape in artwork
            ]
        if polarized:
            definition["pins"][0]["label"], definition["pins"][1]["label"] = "+", "−"
            definition["defaultProperties"][CAPACITANCE_PROPERTY] = 10_000.0
            definition["description"] = "Polarized capacitor. Pin 1 is positive. " + definition["description"]
        elif kind == CERAMIC_104_KIND:
            definition["description"] = "104 ceramic capacitor, 100 nF (0.1 µF). " + definition["description"]
        aliases[kind] = definition
    return aliases


def format_capacitance(nanofarads: float) -> str:
    """@brief Format a capacitance for a schematic caption or PCB value.
    @param nanofarads Validated capacitance in nF.
    @return Text in pF, nF, µF, mF or F, scaled to the value.
    """
    for scale, unit in ((1e9, "F"), (1e6, "mF"), (1e3, "µF"), (1, "nF")):
        if nanofarads >= scale:
            return f"{nanofarads / scale:g} {unit}"
    return f"{nanofarads * 1000:g} pF"
