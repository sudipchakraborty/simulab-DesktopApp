"""@brief Input dialogs for native PCB editing tools."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHeaderView, QLabel, QLineEdit,
    QTableWidget,
)

from .editor_grid import LengthSpinBox


def _form(parent, title, name):
    dialog = QDialog(parent)
    dialog.setObjectName(name)
    dialog.setWindowTitle(title)
    return dialog, QFormLayout(dialog)


def _accepted(dialog, form):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted


def _length(form, name, label, value, unit, minimum, maximum, step):
    control = LengthSpinBox(minimum, maximum, step_mm=step)
    control.setObjectName(name)
    control.set_unit(unit)
    control.set_value_mm(value)
    form.addRow(label, control)
    return control


def footprint_properties(parent, placement: dict, unit: str) -> dict | None:
    """@brief Get placement, board side, labels and lock state for one footprint.
    @param parent Owning PCB window.
    @param placement Current native footprint fields, with position in millimeters.
    @param unit Display unit for editable coordinates.
    @return Changed values, or None if the user cancels.
    """
    dialog, form = _form(parent, f"Footprint {placement['reference']}", "pcbMoveFootprintDialog")
    reference = QLineEdit(placement["reference"])
    reference.setObjectName("pcbFootprintReference")
    reference.setMaxLength(64)
    form.addRow("Reference", reference)
    value = QLineEdit(placement["value"])
    value.setObjectName("pcbFootprintValue")
    value.setMaxLength(200)
    form.addRow("Value", value)
    position = {axis: _length(form, f"pcbMoveFootprint_{axis}", axis.upper(), placement[axis], unit,
                              -2000, 2000, 0.1) for axis in ("x", "y")}
    angle = QDoubleSpinBox()
    angle.setObjectName("pcbMoveFootprint_angle")
    angle.setRange(-360, 360)
    angle.setSingleStep(15)
    angle.setSuffix("°")
    angle.setValue(placement.get("angle", 0.0))
    form.addRow("Rotation", angle)
    side = QComboBox()
    side.setObjectName("pcbFootprintSide")
    side.addItem("Front", "front")
    side.addItem("Back", "back")
    side.setCurrentIndex(side.findData(placement.get("side", "front")))
    form.addRow("Board side", side)
    locked = QCheckBox()
    locked.setChecked(placement.get("locked", False))
    form.addRow("Locked", locked)
    def values():
        return {**{axis: control.value_mm() for axis, control in position.items()},
                "angle": angle.value(), "side": side.currentData(), "reference": reference.text().strip(),
                "value": value.text(), "locked": locked.isChecked()}

    initial = values()
    if not _accepted(dialog, form):
        return None
    return {key: value for key, value in values().items() if value != initial[key]}


def rectangular_outline(parent, outline: dict, unit: str, *, title="Resize Board Outline") -> dict | None:
    """@brief Get the revised width and height of an existing rectangular outline.
    @param parent Owning PCB window.
    @param outline Current outline width and height in millimeters.
    @param unit Display unit for dimensions.
    @param title Dialog heading supplied by the editing workflow.
    @return Revised dimensions in millimeters, or None if the user cancels.
    """
    dialog, form = _form(parent, title, "pcbOutlineDialog")
    fields = {axis: _length(form, f"pcbOutline_{axis}", axis.title(), outline[axis], unit, 1, 2000, 0.5)
              for axis in ("width", "height")}
    return {axis: field.value_mm() for axis, field in fields.items()} if _accepted(dialog, form) else None


def standalone_footprint_properties(parent, label, pads, references, nets, center, unit):
    """@brief Ask for a standalone footprint's labels, position and optional pad nets.
    @param parent Owning workspace.
    @param label Default footprint value.
    @param pads Distinct numbered electrical pads from the footprint file.
    @param references Existing references used to suggest an unused designator.
    @param nets Existing net names offered in each editable pad field.
    @param center Initial board coordinates in millimetres.
    @param unit Workspace display units.
    @return Native edit fields or None when cancelled.
    """
    dialog, form = _form(parent, "Place Footprint", "pcbPlaceFootprintDialog")
    used = {reference.upper() for reference in references}
    number = next(index for index in range(1, len(used) + 2) if f"U{index}" not in used)
    reference = QLineEdit(f"U{number}")
    reference.setMaxLength(64)
    value = QLineEdit(label)
    value.setMaxLength(200)
    form.addRow("Reference", reference)
    form.addRow("Value", value)
    x = _length(form, "pcbPlaceX", "X", center[0], unit, -5000, 5000, .1)
    y = _length(form, "pcbPlaceY", "Y", center[1], unit, -5000, 5000, .1)
    fields = {}
    if pads:
        help_text = QLabel("Set the same net name on pads you want to connect.")
        help_text.setWordWrap(True)
        form.addRow(help_text)
        table = QTableWidget(len(pads), 1)
        table.setHorizontalHeaderLabels(["Net"])
        table.setVerticalHeaderLabels(pads)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(min(220, 34 + len(pads) * 30))
        for index, pad in enumerate(pads):
            field = QComboBox()
            field.setEditable(True)
            field.setAccessibleName(f"Net for pad {pad}")
            field.lineEdit().setMaxLength(200)
            field.addItems(("", *nets))
            table.setCellWidget(index, 0, field)
            fields[pad] = field
        form.addRow(table)
    if not _accepted(dialog, form):
        return None
    return {"reference": reference.text(), "value": value.text(), "x": x.value_mm(), "y": y.value_mm(),
            "pad_nets": {pad: field.currentText().strip() for pad, field in fields.items() if field.currentText().strip()}}


def track_dimensions(parent, title, *, layers, layer, width, unit) -> dict | None:
    """@brief Get the copper layer and trace width for manual routing or segment editing.
    @param parent Owning PCB window.
    @param title Dialog title for the current editing command.
    @param layers Available copper layers from the board.
    @param layer Initially selected copper layer.
    @param width Initial trace width in millimeters.
    @param unit Display unit for width.
    @return Selected copper layer and width, or None if the user cancels.
    """
    dialog, form = _form(parent, title, "pcbTrackDialog")
    choices = QComboBox()
    choices.setObjectName("pcbTrackLayer")
    choices.addItems(tuple(layers))
    index = choices.findText(layer)
    choices.setCurrentIndex(max(0, index))
    form.addRow("Copper layer", choices)
    size = _length(form, "pcbTrackWidth", "Trace width", width, unit, 0.01, 20, 0.05)
    return {"layer": choices.currentText(), "width": size.value_mm()} if _accepted(dialog, form) else None
