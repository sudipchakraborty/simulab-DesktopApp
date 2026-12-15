"""@brief Native full-screen presentation for the stone door example."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .simulation3d_canvas import SceneCanvas


class StoneGatePresentation(QWidget):
    """@brief Present the stone doorway without the scene editor controls.

    @param parent Scene window that owns the geometry and playback clock.
    """

    runRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("simulation3dStonePresentation")
        self.setWindowTitle("chiching Fak — 3D Simulation")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("""
            QPushButton { background: #302921; color: #f4e5cd; border: 1px solid #685741;
                          border-radius: 5px; padding: 7px 12px; }
            QPushButton:hover, QPushButton:focus { border-color: #c4a16d; }
            QPushButton#simulation3dStoneRun { background: #dfbc82; color: #231b13; }
        """)
        self.canvas = SceneCanvas(self, presentation=True)
        self.canvas.front_view()
        self.canvas.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._fit = True

        shell = QGridLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.addWidget(self.canvas, 0, 0)
        overlay = QWidget(self)
        layout = QVBoxLayout(overlay)
        layout.setContentsMargins(24, 20, 24, 20)
        top_row = QHBoxLayout()
        self.camera_monitor = QFrame(overlay)
        self.camera_monitor.setStyleSheet("background-color: #211e1a; color: #f4e5cd; border-radius: 5px;")
        camera_layout = QVBoxLayout(self.camera_monitor)
        camera_layout.setContentsMargins(7, 7, 7, 7)
        self.camera_preview = QLabel(self.camera_monitor)
        self.camera_preview.setObjectName("simulation3dStoneCameraPreview")
        self.camera_preview.setAccessibleName("Live two-hand camera preview")
        self.camera_preview.setFixedSize(216, 144)
        self.camera_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.camera_preview.setStyleSheet("background-color: #101923;")
        self.camera_hint = QLabel(self.camera_monitor)
        self.camera_hint.setWordWrap(True)
        self.camera_hint.setMaximumWidth(216)
        camera_layout.addWidget(self.camera_preview)
        camera_layout.addWidget(self.camera_hint)
        self.camera_monitor.hide()
        top_row.addWidget(self.camera_monitor, 0, Qt.AlignmentFlag.AlignTop)
        top_row.addStretch(1)
        leave = QPushButton("Exit full screen (Esc)", overlay)
        leave.clicked.connect(self.close)
        top_row.addWidget(leave, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)
        layout.addStretch(1)

        panel = QFrame(overlay)
        panel.setObjectName("stoneGateCommandBar")
        panel.setStyleSheet("""
            QFrame#stoneGateCommandBar { background: #211e1a; border: 1px solid #51493c; border-radius: 8px; }
            QLabel { color: #f4e5cd; background: transparent; font-size: 14px; }
        """)
        row = QHBoxLayout(panel)
        row.setContentsMargins(18, 10, 18, 10)
        row.setSpacing(22)
        commands = QLabel("Open · hands apart or chi ching fakh    /    Close · hands close together or chi ching bondh", panel)
        commands.setWordWrap(True)
        row.addWidget(commands)
        row.addStretch(1)
        status_column = QVBoxLayout()
        status_column.setSpacing(2)
        self.motion_status = QLabel("Door closed", panel)
        self.voice_status = QLabel(panel)
        self.voice_status.setWordWrap(True)
        self.voice_status.setMaximumWidth(375)
        self.voice_status.setStyleSheet("color: #cabb9e; font-size: 12px;")
        status_column.addWidget(self.motion_status)
        status_column.addWidget(self.voice_status)
        row.addLayout(status_column)
        self.run_button = QPushButton("Run scene", panel)
        self.run_button.setObjectName("simulation3dStoneRun")
        self.run_button.clicked.connect(self.runRequested)
        row.addWidget(self.run_button)
        layout.addWidget(panel)
        shell.addWidget(overlay, 0, 0)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close()
            return
        super().keyPressEvent(event)

    def present(self) -> None:
        """@brief Open the full-screen view and fit it to the next scene frame."""
        self._fit = True
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def set_camera_preview(self, picture, hand_count: int) -> None:
        """@brief Display the local camera preview and whether both hands are visible."""
        if picture is None or picture.isNull():
            return
        self.camera_preview.setPixmap(picture.scaled(self.camera_preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))
        self.camera_preview.show()
        hint = "Both hands visible" if hand_count == 2 else "Show both hands"
        if self.camera_hint.text() != hint:
            self.camera_hint.setText(hint)
        self.camera_monitor.show()

    def clear_camera(self) -> None:
        """@brief Drop the previous camera image when capture ends."""
        self.camera_preview.clear()
        self.camera_monitor.hide()

    def display(self, visual, extent, *, playing: bool, motion: str, voice: str, camera: str) -> None:
        """@brief Synchronize the displayed door and controls with the active scene."""
        self.canvas.set_scene((visual,))
        if self._fit:
            self.canvas.fit_view(minimum_extent=extent)
            self._fit = False
        if self.motion_status.text() != motion:
            self.motion_status.setText(motion)
        if self.voice_status.text() != voice:
            self.voice_status.setText(voice)
        self.voice_status.setVisible(bool(voice))
        picture = self.camera_preview.pixmap()
        if picture is None or picture.isNull():
            self.camera_preview.hide()
            if self.camera_hint.text() != camera:
                self.camera_hint.setText(camera)
            self.camera_monitor.setVisible(bool(camera))
        self.run_button.setVisible(not playing)
