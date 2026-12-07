"""@brief Request layer, net and clearance for a marked PCB copper polygon."""

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QMessageBox

from ..pcb.routing import read_routing_defaults
from .editor_grid import LengthSpinBox


def copper_pour_options(parent, design, board_path=None, *, preferred_layer=None):
    """@brief Prompt for native copper zone settings after the polygon is drawn.
    @param parent Owning PCB workspace.
    @param design Current inspected PCB data containing active layers and nets.
    @param board_path Optional companion project for default clearance.
    @param preferred_layer Copper layer initially selected when it is enabled.
    @return Layer, net and millimetre clearance if accepted, or None if cancelled.
    """
    layers = design.get("copper_layers", ())
    if not layers:
        QMessageBox.information(parent, "Copper pour", "Open a board with an enabled copper layer first.")
        return None
    dialog = QDialog(parent)
    dialog.setObjectName("pcbCopperPourOptions")
    dialog.setWindowTitle("Copper pour")
    form = QFormLayout(dialog)

    layer = QComboBox()
    layer.setObjectName("pcbCopperPourLayer")
    layer.addItems(layers)
    if preferred_layer in layers:
        layer.setCurrentText(preferred_layer)
    net = QComboBox()
    net.setObjectName("pcbCopperPourNet")
    net.addItem("No net (isolated copper)", "")
    names = {row["net"] for family in ("pads", "tracks", "arcs", "vias", "zones")
             for row in design.get(family, ()) if row.get("net")}
    for name in sorted(names, key=str.casefold):
        net.addItem(name, name)
    if ground := next((name for name in sorted(names) if name.casefold() == "gnd"), None):
        net.setCurrentIndex(net.findData(ground))
    elif names:
        net.setCurrentIndex(1)

    clearance = LengthSpinBox(.01, 20., decimals=3, step_mm=.05)
    clearance.setObjectName("pcbCopperPourClearance")
    clearance.setAccessibleName("Copper clearance")
    clearance.setToolTip("Copper spacing in board units. Board rules may require a larger spacing.")
    default = .2
    if board_path is not None:
        try:
            default = read_routing_defaults(board_path)[0].clearance
        except (OSError, ValueError):
            pass
    clearance.set_value_mm(max(default, .01))
    form.addRow("Layer", layer)
    form.addRow("Net", net)
    form.addRow("Clearance", clearance)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Pour Copper")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return {"layer": layer.currentText(), "net": net.currentData(), "clearance": clearance.value_mm()}
