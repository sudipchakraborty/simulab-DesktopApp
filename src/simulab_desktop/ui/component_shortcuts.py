"""@brief Registry-driven component categories and placement shortcuts."""

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMenuBar

from ..core.variants import OPTOELECTRONICS
from .connection_tools import ConnectionTools


_DIRECT_CATEGORIES = (
    (OPTOELECTRONICS, OPTOELECTRONICS),
    ("Relays", "Relays"),
    ("Switches", "Switches"),
    ("Resistors", "Resistors"),
    ("Power", "Power"),
    ("Microcontroller", "Controllers"),
)
_REMAINING_ORDER = ("Sensor", "Actuator", "Module", "Robotics", "Meter", "Instrument")


def component_categories(registry):
    """@brief Group the registry's components in palette order.
    @param registry Component registry supplied by the host.
    @return Ordered category names and their name-sorted (kind, definition) entries.
    """
    groups = {}
    for kind, definition in sorted(registry.definitions.items(), key=lambda item: item[1]["name"].casefold()):
        category = definition["category"]
        if category.casefold() == "leds":
            category = OPTOELECTRONICS
        groups.setdefault(category, []).append((kind, definition))
    categories = [category for category, _ in _DIRECT_CATEGORIES] + ["Connection", *_REMAINING_ORDER]
    categories.extend(sorted(groups.keys() - set(categories), key=str.casefold))
    return {category: groups[category] for category in categories if category in groups}


class ComponentShortcuts(QObject):
    """@brief Append component menus to an existing menu bar.
    @param registry Definitions and placement kinds from the host.
    @param menubar Menu bar that owns the component and wiring menus.
    """

    place_requested = Signal(str)

    def __init__(self, registry, menubar: QMenuBar):
        super().__init__(menubar)
        self.registry = registry
        self.menus = {category: menubar.addMenu(label) for category, label in _DIRECT_CATEGORIES}
        self.more = menubar.addMenu("More")
        self.wiring = ConnectionTools(menubar)
        menubar.addMenu(self.wiring)
        self.wiring.place_requested.connect(self.place_requested.emit)
        self.refresh()

    def refresh(self):
        """@brief Reflect additions from local plugins and the component editor."""
        groups = component_categories(self.registry)
        for category, menu in self.menus.items():
            menu.clear()
            self._add_parts(menu, groups.pop(category, ()))
            menu.menuAction().setEnabled(bool(menu.actions()))
        self.wiring.set_components(groups.pop("Connection", ()))
        self.more.clear()
        for category, entries in groups.items():
            self._add_parts(self.more.addMenu(category), entries)
        self.more.menuAction().setEnabled(bool(self.more.actions()))

    def _add_parts(self, menu, entries):
        for kind, definition in entries:
            action = menu.addAction(definition["name"])
            action.setData(kind)
            action.setStatusTip(definition.get("description", ""))
            action.triggered.connect(lambda _checked=False, value=kind: self.place_requested.emit(value))
