"""@brief Compact controls shared by the PCB canvas and Route menu."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .editor_grid import LengthSpinBox


class ManualRouteControls(QWidget):
    """@brief Stack manual routing tools at the top of a narrow sidebar."""

    options_changed = Signal()
    via_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pcbRouteControls")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 3, 5, 3)
        layout.setSpacing(6)
        self.select = QToolButton()
        self.select.setObjectName("pcbSelectTool")
        self.select.setText("Select Objects")
        self.select.setToolTip("Use the pointer to select, move and resize board objects.")
        self.select.setCheckable(True)
        self.select.setChecked(True)
        self.select.clicked.connect(self._keep_selection_checked)
        self.select.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.select)
        self.route = QToolButton()
        self.route.setObjectName("pcbRouteTool")
        self.route.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.route)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)

        self.layer = QComboBox()
        self.layer.setObjectName("pcbRouteLayer")
        self.layer.setToolTip("Choose the copper layer. During routing, the next click places a through-via to this layer.")
        self.layer.currentIndexChanged.connect(self.options_changed)
        label = QLabel("Layer")
        label.setBuddy(self.layer)
        form.addRow(label, self.layer)

        self.width = LengthSpinBox(.01, 20, decimals=4, step_mm=.05)
        self.width.setObjectName("pcbRouteWidth")
        self.width.setAccessibleName("Track width")
        self.width.setToolTip("Width used for the current trace, in the workspace's display units.")
        self.width.value_mm_changed.connect(self.options_changed)
        label = QLabel("Width")
        label.setBuddy(self.width)
        form.addRow(label, self.width)

        self.geometry = QComboBox()
        self.geometry.setObjectName("pcbRouteGeometry")
        self.geometry.setAccessibleName("Route bends")
        for title, value in (("45°", "45"), ("45° reversed", "45-reversed"), ("Free angle", "free")):
            self.geometry.addItem(title, value)
        self.geometry.currentIndexChanged.connect(self.options_changed)
        label = QLabel("Bend")
        label.setBuddy(self.geometry)
        form.addRow(label, self.geometry)

        self.via = QToolButton()
        self.via.setObjectName("pcbRouteVia")
        self.via.setText("Via")
        self.via.setToolTip("Place a through-via on the next click (V)")
        self.via.setCheckable(True)
        self.via.setEnabled(False)
        self.via.clicked.connect(self.via_requested)
        layout.addWidget(self.via)
        layout.addStretch(1)

    def set_routing_mode(self, active: bool) -> None:
        """@brief Indicate whether clicks select objects or draw copper tracks."""
        with QSignalBlocker(self.select):
            self.select.setChecked(not active)

    def _keep_selection_checked(self):
        self.select.setChecked(True)

    def set_layers(self, layers) -> None:
        """@brief Show the enabled copper layers and keep the current selection when available.
        @param layers Standard KiCad copper layer names.
        """
        layers = tuple(layers)
        previous = self.layer.currentText()
        if tuple(self.layer.itemText(index) for index in range(self.layer.count())) != layers:
            with QSignalBlocker(self.layer):
                self.layer.clear()
                self.layer.addItems(layers)
                self.layer.setCurrentIndex(max(0, self.layer.findText(previous)))

    def select_layer(self, layer: str) -> None:
        """@brief Reflect the sketch layer or its next via destination without changing the sketch.
        @param layer Standard KiCad copper layer name.
        """
        with QSignalBlocker(self.layer):
            self.layer.setCurrentText(layer)
