"""@brief Native controls and live preview for the 3D classroom examples."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget

from ..simulation3d.demo_capture import DemoCamera
from ..simulation3d.speech import SpeechCarInput, SpeechPuppyInput
from ..simulation3d.vision import PROP_GUIDES


_TIPS = {
    "dog": "Say “puppy stop” to quiet the bark. Keep both shoulders in view and raise one hand above your shoulder to make the puppy back away. You can also teach it a biscuit or an upright stick.",
    "humanoid": "Keep both shoulders and your hands in the preview. Raise a hand or wave to see the robot follow. Step back to include your legs.",
    "car": "Say forward, reverse, left, right, or stop. Show an open hand up or down, point left or right, or make a fist to stop.",
    "face": "Look at the camera and click Register face. The gate opens for a registered face and closes three seconds after it is fully open.",
    "stone": "After the first opening and closing, say “chi ching fakh” to open and “chi ching bondh” to close.",
}
_VOICE_READY = {"car": "Listening for driving commands", "dog": "Listening for ‘puppy stop’",
                "stone": "Listening for Bengali commands"}
_POSE_SEGMENTS = ((11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24),
                  (23, 24), (23, 25), (25, 27), (24, 26), (26, 28))
_HAND_SEGMENTS = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
                  (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15),
                  (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17))


class DemoInputs(QWidget):
    """@brief Present live media sessions for the active scene behavior.

    @param model_directory Directory containing the learner's local pose and hand models.
    @param parent Owner of the dock content.
    """

    cameraFrame = Signal(object, float)
    voiceCommand = Signal(str)
    cameraEnded = Signal()
    voiceEnded = Signal()
    playRequested = Signal()
    dogCue = Signal(str)

    def __init__(self, model_directory: Path, parent=None, *, camera_factory=DemoCamera,
                 voice_factory=SpeechCarInput, puppy_voice_factory=SpeechPuppyInput, stone_voice_factory=None):
        super().__init__(parent)
        self.setObjectName("simulation3dDemoInputs")
        self.setMinimumWidth(268)
        self.model_directory = Path(model_directory)
        self._camera_factory, self._voice_factory = camera_factory, voice_factory
        self._puppy_voice_factory = puppy_voice_factory
        self._stone_voice_factory = stone_voice_factory or self._create_stone_voice
        self._mode = ""
        self._camera = None
        self._camera_enabled = False
        self._restart_camera = False
        self._voice = None
        self._first_frame = True
        self._face_registerable = False

        layout = QVBoxLayout(self)
        self.instructions = QLabel()
        self.instructions.setWordWrap(True)
        layout.addWidget(self.instructions)
        self.camera_number = QSpinBox()
        self.camera_number.setRange(0, 8)
        self.camera_number.setAccessibleName("Camera number")
        self.camera_button = QPushButton("Start camera")
        self.camera_button.clicked.connect(self._toggle_camera)
        camera_row = QHBoxLayout()
        self.camera_label = QLabel("Camera")
        camera_row.addWidget(self.camera_label)
        camera_row.addWidget(self.camera_number)
        camera_row.addWidget(self.camera_button, 1)
        layout.addLayout(camera_row)
        self.camera_status = QLabel()
        self.camera_status.setWordWrap(True)
        layout.addWidget(self.camera_status)

        self.preview = QLabel()
        self.preview.setObjectName("simulation3dCameraPreview")
        self.preview.setAccessibleName("Live camera preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.preview.setFixedHeight(156)
        self.preview.setStyleSheet("background-color: #101923; border: 1px solid #395163;")
        layout.addWidget(self.preview)

        self.register_face_button = QPushButton("Register face")
        self.register_face_button.setObjectName("simulation3dRegisterFaceButton")
        self.register_face_button.setToolTip(f"Save a face sample to {self.model_directory.parent / 'faces'}")
        self.register_face_button.clicked.connect(self._register_face)
        layout.addWidget(self.register_face_button)
        self.face_status = QLabel()
        self.face_status.setWordWrap(True)
        layout.addWidget(self.face_status)

        self.calibration = QWidget()
        calibration_row = QHBoxLayout(self.calibration)
        calibration_row.setContentsMargins(0, 0, 0, 0)
        self.prop = QComboBox()
        for title, key in (("Biscuit", "treat"), ("Stick", "stick"), ("Empty background", "background")):
            self.prop.addItem(title, key)
        self.learn = QPushButton("Learn from guide")
        self.learn.clicked.connect(self._calibrate)
        calibration_row.addWidget(self.prop, 1)
        calibration_row.addWidget(self.learn)
        layout.addWidget(self.calibration)

        self.rehearsal = QWidget()
        rehearsal_layout = QVBoxLayout(self.rehearsal)
        rehearsal_layout.setContentsMargins(0, 0, 0, 0)
        for options in ((("Biscuit", "treat"), ("Raise stick", "threat"), ("Lower stick", "lowered")),
                        (("Raise hand", "hand"), ("Quiet puppy", "quiet"))):
            row = QHBoxLayout()
            for title, cue in options:
                button = QPushButton(title)
                button.clicked.connect(lambda _checked=False, key=cue: self.dogCue.emit(key))
                row.addWidget(button)
            rehearsal_layout.addLayout(row)
        self.rehearsal_heading = QLabel("Rehearse without camera")
        layout.addWidget(self.rehearsal_heading)
        layout.addWidget(self.rehearsal)

        self.voice_button = QPushButton("Start microphone")
        self.voice_button.clicked.connect(self._toggle_voice)
        self.voice_status = QLabel()
        self.voice_status.setWordWrap(True)
        layout.addWidget(self.voice_button)
        layout.addWidget(self.voice_status)
        self.motion_status = QLabel()
        self.motion_status.setWordWrap(True)
        layout.addWidget(self.motion_status)
        layout.addStretch(1)
        self._timer = QTimer(self, interval=60)
        self._timer.timeout.connect(self._poll)
        self.set_mode("")

    def set_mode(self, mode: str) -> None:
        """@brief Switch examples and drop all live capture subscriptions."""
        self.stop()
        self._mode = mode
        self.instructions.setText(_TIPS.get(mode, ""))
        self.camera_status.clear()
        self.voice_status.clear()
        self.motion_status.clear()
        self._refresh()

    def set_motion_status(self, status: str) -> None:
        """@brief Show the detected cue or movement without repeated layout updates."""
        if self.motion_status.text() != status:
            self.motion_status.setText(status)

    def stop(self) -> None:
        """@brief Release capture when the example or its window closes."""
        self._stop_camera()
        self._stop_voice()

    def start_scene_inputs(self) -> None:
        """@brief Start the local inputs required by the active scene model."""
        if self._mode == "stone":
            self._start_voice(play_on_ready=False)
            return
        if self._mode not in {"dog", "humanoid", "face"}:
            return
        if not self._camera_enabled and self._camera is not None and self._camera.is_running:
            self._restart_camera = True
        else:
            self._start_camera(play_on_ready=False)
        if self._mode == "dog":
            self._start_voice(play_on_ready=False)

    def _toggle_camera(self):
        if self._camera_enabled:
            self._stop_camera()
        else:
            self._start_camera(play_on_ready=True)

    def _start_camera(self, *, play_on_ready):
        if not self._mode or self._camera_enabled or (self._camera is not None and self._camera.is_running):
            return
        self._camera = self._camera_factory(self._mode, self.camera_number.value(), self.model_directory)
        self._camera_enabled = True
        self._first_frame = True
        self._camera_plays_on_ready = play_on_ready
        self.cameraEnded.emit()
        self.camera_status.setText("Starting camera…")
        self._refresh()
        self._camera.start()
        self._timer.start()

    def _stop_camera(self, status=""):
        self._restart_camera = False
        if self._camera_enabled:
            self._camera.stop()
            self._camera_enabled = False
            self.cameraEnded.emit()
        self.preview.clear()
        self._face_registerable = False
        self.face_status.clear()
        self.camera_status.setText(status)
        self._refresh()

    def _calibrate(self):
        if self._camera_enabled and self._camera.calibrate(self.prop.currentData()):
            self.camera_status.setText("Learning from the current preview…")

    def _register_face(self):
        if self._camera_enabled and self._face_registerable and self._camera.calibrate("face"):
            self.camera_status.setText("Registering the face…")

    def _show_face_status(self, face):
        self._face_registerable = face is not None and face.registerable
        self.register_face_button.setEnabled(self._face_registerable)
        if face is None or not face.face_count:
            status = "No face in view"
        elif face.face_count > 1:
            status = "Show one face at a time"
        elif face.matched:
            status = "Registered face recognized"
        elif face.registerable:
            status = "Unregistered face detected" if face.registered_count else "Face ready to register"
        else:
            status = "Move closer and look at the camera"
        if self.face_status.text() != status:
            self.face_status.setText(status)

    def _toggle_voice(self):
        if self._voice is not None:
            self._stop_voice()
        else:
            self._start_voice(play_on_ready=True)

    def _create_stone_voice(self):
        from ..simulation3d.stone_speech import SpeechStoneDoorInput
        from ..simulation3d.stone_speech_assets import stone_speech_model_directory

        return SpeechStoneDoorInput(model_directory=stone_speech_model_directory(self.model_directory.parent.parent))

    def _start_voice(self, *, play_on_ready):
        factory = {"car": self._voice_factory, "dog": self._puppy_voice_factory,
                   "stone": self._stone_voice_factory}.get(self._mode)
        if self._voice is not None or factory is None:
            return
        try:
            reader = factory()
            reader.start()
        except (RuntimeError, OSError) as error:
            self.voice_status.setText(str(error))
            return
        self._voice = reader
        self._voice_plays_on_ready = play_on_ready
        self.voice_status.setText("Starting offline speech recognition…")
        self._refresh()
        self._timer.start()

    def _stop_voice(self, status=""):
        if self._voice is not None:
            reader, self._voice = self._voice, None
            reader.stop()
            self.voiceEnded.emit()
        self.voice_status.setText(status)
        self._refresh()

    def _poll(self):
        if self._camera_enabled:
            for update in self._camera.poll():
                if update.kind == "error":
                    self._stop_camera(update.text)
                    break
                if update.kind != "frame":
                    self.camera_status.setText(update.text)
                    continue
                if self._first_frame:
                    self._first_frame = False
                    self.camera_status.setText("Camera active")
                    self._refresh()
                    if self._camera_plays_on_ready:
                        self.playRequested.emit()
                self._render_preview(update.frame)
                if self._mode == "face":
                    self._show_face_status(update.frame.face)
                self.cameraFrame.emit(update.frame, update.time)
        if self._voice is not None:
            for event in self._voice.poll():
                if event.kind == "error":
                    self._stop_voice(event.value)
                    break
                if event.kind == "ready":
                    self.voice_status.setText(_VOICE_READY[self._mode])
                    if self._voice_plays_on_ready:
                        self.playRequested.emit()
                elif event.kind == "command":
                    self.voiceCommand.emit(event.value)
        if not self._camera_enabled and (self._camera is None or not self._camera.is_running):
            self._camera = None
            if self._restart_camera:
                self._restart_camera = False
                self._start_camera(play_on_ready=False)
            else:
                self._refresh()
                if self._voice is None:
                    self._timer.stop()

    def _refresh(self):
        camera = self._camera_enabled
        available = self._camera is None or not self._camera.is_running
        self.camera_number.setEnabled(not camera and available)
        self.camera_button.setEnabled(camera or available)
        self.camera_button.setText("Stop camera" if camera else "Start camera")
        for widget in (self.camera_label, self.camera_number, self.camera_button, self.camera_status):
            widget.setVisible(self._mode != "stone")
        self.preview.setVisible(camera)
        dog = self._mode == "dog"
        face = self._mode == "face"
        self.register_face_button.setVisible(face)
        self.register_face_button.setEnabled(camera and self._face_registerable)
        self.face_status.setVisible(face)
        self.calibration.setVisible(camera and dog)
        self.learn.setEnabled(camera and not self._first_frame)
        for widget in (self.rehearsal_heading, self.rehearsal):
            widget.setVisible(dog and not camera)
        for widget in (self.voice_button, self.voice_status):
            widget.setVisible(self._mode in _VOICE_READY)
        self.voice_button.setText("Stop microphone" if self._voice is not None else "Start microphone")

    def _render_preview(self, frame):
        rgb = frame.rgb
        height, width = rgb.shape[:2]
        image = QImage(rgb.data, width, height, int(rgb.strides[0]), QImage.Format.Format_RGB888).copy()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#64eadb"), 3.))
        if self._mode == "face" and frame.face is not None and frame.face.bounds is not None:
            x, y, width_px, height_px = frame.face.bounds
            painter.setPen(QPen(QColor("#64eadb" if frame.face.matched else "#f2d382"), 3.))
            painter.drawRect(QRectF(x, y, width_px, height_px))
        if self._mode == "dog":
            guide = PROP_GUIDES.get(self.prop.currentData())
            if guide is not None:
                x, y, right, bottom = guide
                painter.setPen(QPen(QColor("#f2d382"), 2., Qt.PenStyle.DashLine))
                painter.drawRect(QRectF(x * width, y * height, (right - x) * width, (bottom - y) * height))
            if frame.prop_bounds is not None:
                x, y, w, h = frame.prop_bounds
                painter.setPen(QPen(QColor("#ff806b" if frame.stick_raised else "#64eadb"), 3.))
                painter.drawRect(QRectF(x * width, y * height, w * width, h * height))
        points = frame.hand if self._mode == "car" else frame.pose
        segments = _HAND_SEGMENTS if self._mode == "car" else _POSE_SEGMENTS
        painter.setPen(QPen(QColor("#ff806b" if self._mode == "dog" and frame.hand_threat else "#64eadb"), 3.))
        if points:
            for start, end in segments:
                a, b = points[start], points[end]
                if min(a.visibility, b.visibility) >= .55:
                    painter.drawLine(QPointF(a.x * width, a.y * height), QPointF(b.x * width, b.y * height))
        painter.end()
        scaled = image.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.preview.setPixmap(QPixmap.fromImage(scaled))
