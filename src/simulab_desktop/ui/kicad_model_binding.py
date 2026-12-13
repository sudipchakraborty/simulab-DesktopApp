"""@brief Explicitly bind an imported drawing to an available simulation model."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QScrollArea, QVBoxLayout, QWidget)


class KiCadModelBindingDialog(QDialog):
    """@brief Collect a one-to-one pin map and a genuine model for an imported drawing.
    @param pins Imported terminal presentations in their current drawing order.
    @param models Host-owned catalogue of electrically implemented models.
    @param parent Optional native dialog owner.
    """

    def __init__(self, pins, models, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Assign a Simulation Model")
        self.setObjectName("kicadModelBindingDialog")
        self._pins = [pin for pin in pins if not pin.schematic_only]
        self._models = models
        self._fields = {}
        layout = QVBoxLayout(self)
        note = QLabel("Choose the model that implements this part. Match every KiCad terminal to its electrical pin.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.selector = QComboBox()
        self.selector.setObjectName("kicadSimulationModel")
        self.selector.addItem("Choose a model", "")
        for kind, definition in sorted(models.items(), key=lambda item: item[1]["name"].casefold()):
            if len(definition["pins"]) == len(self._pins):
                self.selector.addItem(definition["name"], kind)
        layout.addWidget(self.selector)
        scrolling = QScrollArea()
        scrolling.setWidgetResizable(True)
        host = QWidget()
        self._form = QFormLayout(host)
        scrolling.setWidget(host)
        layout.addWidget(scrolling, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._use = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._use.setText("Use Model")
        self._use.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.selector.currentIndexChanged.connect(self._show_model_pins)
        self.resize(480, 430)

    @property
    def model(self):
        """@brief Return the chosen model ID, or an empty string."""
        return self.selector.currentData()

    @property
    def mapping(self):
        """@brief Return source pin IDs mapped to the model's stable terminal IDs."""
        return {pin: field.currentData() for pin, field in self._fields.items()}

    def _show_model_pins(self):
        self._fields.clear()
        while self._form.rowCount():
            self._form.removeRow(0)
        pins = self._models.get(self.model, {}).get("pins", ())
        for pin in self._pins if pins else ():
            field = QComboBox()
            field.addItem("Choose a pin", "")
            matched = []
            for target in pins:
                identity = target["id"]
                field.addItem(identity, identity)
                if pin.label.casefold() in {identity.casefold(), target["label"].casefold()}:
                    matched.append(identity)
            if len(matched) == 1:
                field.setCurrentIndex(field.findData(matched[0]))
            label = QLabel(f"{', '.join(pin.kicad.numbers)} · {pin.label}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setBuddy(field)
            self._form.addRow(label, field)
            self._fields[pin.pin_id] = field
            field.currentIndexChanged.connect(self._validate)
        self._validate()

    def _validate(self):
        picked = set(self.mapping.values())
        self._use.setEnabled(bool(picked and "" not in picked and len(picked) == len(self._pins)))
