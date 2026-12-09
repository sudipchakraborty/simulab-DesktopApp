"""@brief Native prefix entry for two ordinary schematic net labels."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout

from ..core.differential_pairs import differential_pair_names


def prompt_differential_pair(parent, initial: str = "DIFF") -> str | None:
    """@brief Ask for a pair prefix and preview the positive and negative net names.
    @param parent Workspace owning the dialog.
    @param initial Suggested prefix or the current net name of a selected terminal.
    @return Confirmed prefix, or None when cancelled.
    """
    suggested = (initial or "DIFF").strip()
    if suggested.endswith(("_P", "_N")):
        suggested = suggested[:-2]
    dialog = QDialog(parent)
    dialog.setObjectName("differential-pair-dialog")
    dialog.setWindowTitle("Differential Pair")
    field = QLineEdit(suggested)
    field.setObjectName("differential-pair-prefix")
    feedback = QLabel()
    feedback.setTextFormat(Qt.TextFormat.PlainText)
    feedback.setWordWrap(True)
    feedback.setObjectName("differential-pair-names")
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)

    def update(text):
        try:
            names = differential_pair_names(text)
            feedback.setText(", ".join(names))
            confirm.setEnabled(True)
        except ValueError as error:
            feedback.setText(str(error))
            confirm.setEnabled(False)

    field.textChanged.connect(update)
    update(field.text())
    form = QFormLayout()
    form.addRow("Net name prefix", field)
    layout = QVBoxLayout(dialog)
    layout.addLayout(form)
    layout.addWidget(feedback)
    layout.addWidget(buttons)
    field.setFocus()
    field.selectAll()
    return field.text().strip() if dialog.exec() == QDialog.DialogCode.Accepted else None
