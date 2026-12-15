"""@brief Show the gate camera's captured frames and its client playback address."""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget


CAMERA_WIDTH, CAMERA_HEIGHT, CAMERA_FPS = 640, 360, 10


def encode_camera_jpeg(image: QImage) -> bytes:
    """@brief Encode a simulated camera frame as a baseline JPEG for the RTSP service."""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(buffer, "JPEG", 80):
            raise RuntimeError("The camera frame could not be encoded as JPEG.")
    finally:
        buffer.close()
    return bytes(data)


class SurveillancePanel(QWidget):
    """@brief Display a fixed camera preview and a copyable RTSP link."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("simulation3dSurveillancePanel")
        self.setMinimumWidth(316)
        layout = QVBoxLayout(self)
        self.preview = QLabel(self)
        self.preview.setObjectName("simulation3dSurveillancePreview")
        self.preview.setAccessibleName("Simulated gate camera preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.preview.setFixedHeight(180)
        self.preview.setStyleSheet("background-color: #10232a; border: 1px solid #3f636a;")
        layout.addWidget(self.preview)

        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        address_row = QHBoxLayout()
        self.url = QLineEdit(self)
        self.url.setReadOnly(True)
        self.url.setAccessibleName("RTSP stream address")
        self.url.setPlaceholderText("RTSP address")
        address_row.addWidget(self.url, 1)
        self.copy_button = QPushButton("Copy link", self)
        self.copy_button.clicked.connect(self._copy_url)
        address_row.addWidget(self.copy_button)
        layout.addLayout(address_row)
        layout.addStretch(1)
        self.set_stream("", "Run scene to start the gate camera stream.")

    def set_stream(self, address: str, status: str) -> None:
        """@brief Update the live endpoint and server status shown to the user."""
        self.url.setText(address)
        self.copy_button.setEnabled(bool(address))
        self.status.setText(status)

    def set_frame(self, image: QImage) -> None:
        """@brief Update the preview with the frame used by the RTSP encoder."""
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))

    def _copy_url(self):
        QApplication.clipboard().setText(self.url.text())
