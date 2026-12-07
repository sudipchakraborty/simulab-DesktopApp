"""@brief Qt-free custom component design and local library services."""

from .artwork import SYMBOL_ARTWORK_MAX, SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SymbolPrimitive
from .design import (
    PIN_SIDES,
    SYMBOL_DIMENSION_MAX,
    SYMBOL_DIMENSION_MIN,
    SYMBOL_UNITS_PER_MM,
    ComponentDesign,
    PinDesign,
    component_definition,
    editable_model_properties,
    make_component_design,
)
from .library import ComponentLibrary

__all__ = [
    "ComponentDesign",
    "ComponentLibrary",
    "PIN_SIDES",
    "PinDesign",
    "SYMBOL_ARTWORK_MAX",
    "SYMBOL_DIMENSION_MAX",
    "SYMBOL_DIMENSION_MIN",
    "SYMBOL_STROKE_MAX",
    "SYMBOL_STROKE_MIN",
    "SYMBOL_UNITS_PER_MM",
    "SymbolPrimitive",
    "component_definition",
    "editable_model_properties",
    "make_component_design",
]
