"""@brief Registry-driven component categories for placement controls."""

from ..core.capacitors import CAPACITOR_CATEGORY
from ..core.variants import OPTOELECTRONICS, catalog_category


_CATEGORY_ORDER = (OPTOELECTRONICS, "Relays", "Switches", "Resistors", CAPACITOR_CATEGORY, "Power",
                   "Microcontroller", "Connection", "Sensor", "Actuator", "Module", "Robotics", "Meter", "Instrument")


def component_categories(registry):
    """@brief Group the registry's components in palette order.
    @param registry Component registry supplied by the host.
    @return Ordered category names and their name-sorted (kind, definition) entries.
    """
    groups = {}
    for kind, definition in sorted(registry.definitions.items(), key=lambda item: item[1]["name"].casefold()):
        category = catalog_category(definition["category"])
        groups.setdefault(category, []).append((kind, definition))
    categories = list(_CATEGORY_ORDER)
    categories.extend(sorted(groups.keys() - set(categories), key=str.casefold))
    return {category: groups[category] for category in categories if category in groups}
