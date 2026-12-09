"""@brief Shared rules for native No Connect terminal annotations."""

from .ports import LOGICAL_CONNECTION_KINDS


NO_CONNECT_PINS = "noConnectPins"


def supports_no_connect(kind: str, pin: dict) -> bool:
    """@brief Report whether a physical component terminal can carry a local annotation.
    @param kind Registered schematic component kind.
    @param pin Terminal definition from the same component.
    @return True for a physical terminal on a component.
    """
    return kind not in LOGICAL_CONNECTION_KINDS and not pin["electricalType"].startswith("virtual-")
