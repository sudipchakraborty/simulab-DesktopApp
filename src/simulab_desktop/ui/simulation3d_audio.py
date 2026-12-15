"""@brief Play and cancel short local sound effects from a native workspace."""

from pathlib import Path

from PySide6.QtCore import QUrl

try:
    import winsound
except ImportError:
    winsound = None


class WaveSoundPlayer:
    """@brief Play a local WAV without blocking the Qt event loop.

    @param path Path to the sound effect to play.
    @param parent Optional Qt owner of the multimedia effect.
    """

    def __init__(self, path: Path, parent=None):
        self.path = Path(path)
        self._parent = parent
        self._effect = None
        self._started_native = False

    def play(self) -> bool:
        """@brief Request one playback of the configured sound.
        @return True if the audio backend accepted playback.
        """
        if not self.path.is_file():
            return False
        if winsound is not None:
            try:
                winsound.PlaySound(str(self.path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except (OSError, RuntimeError):
                return False
            self._started_native = True
            return True

        if self._effect is None:
            try:
                from PySide6.QtMultimedia import QSoundEffect
            except ImportError:
                return False
            self._effect = QSoundEffect(self._parent)
            self._effect.setSource(QUrl.fromLocalFile(str(self.path.resolve())))
        if self._effect.status() == self._effect.Status.Error:
            return False
        self._effect.play()
        return True

    def stop(self) -> None:
        """@brief Cancel a playing or queued sound effect."""
        if self._started_native:
            self._started_native = False
            try:
                winsound.PlaySound(None, 0)
            except (OSError, RuntimeError):
                pass
        if self._effect is not None:
            self._effect.stop()
