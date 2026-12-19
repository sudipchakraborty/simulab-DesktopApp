"""@brief Reusable interval choices with durations stored in seconds."""

from PySide6.QtWidgets import QComboBox


INTERVAL_SECONDS = (10, 30, *range(60, 3601, 60))


class IntervalPicker(QComboBox):
    """@brief Pick a timer interval and retrieve its duration via currentData().
    @param seconds Initially selected interval, in seconds.
    @param parent Optional owner of this control.
    @param choices Supported positive durations, in seconds.
    """

    def __init__(self, seconds: int, parent=None, *, choices: tuple[int, ...] = INTERVAL_SECONDS):
        super().__init__(parent)
        for duration in choices:
            minutes, remainder = divmod(duration, 60)
            if remainder:
                label = "1 second" if duration == 1 else f"{duration} seconds"
            else:
                label = "1 minute" if minutes == 1 else f"{minutes} minutes"
            self.addItem(label, duration)
        self.setCurrentIndex(choices.index(seconds))
