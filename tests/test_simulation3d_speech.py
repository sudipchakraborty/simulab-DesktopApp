"""@brief Exercise speech input lifecycle and command normalization without a microphone."""

import sys
from time import monotonic, sleep

from simulab_desktop.simulation3d.speech import SpeechCarInput, SpeechEvent


def test_speech_input_reports_commands_and_releases_the_recognizer():
    command = [sys.executable, "-u", "-c", "\n".join((
        "import time",
        "print('ready\\ten-US')",
        "print('phrase\\tturn left')",
        "print('phrase\\tunknown words')",
        "print('phrase\\tgo back')",
        "time.sleep(20)",
    ))]
    voice = SpeechCarInput(command=command)
    assert not voice.is_running
    voice.start()
    try:
        voice.start()
        pending = []
        deadline = monotonic() + 3
        while len(pending) < 3 and monotonic() < deadline:
            pending.extend(voice.poll())
            sleep(.01)
        assert pending == [SpeechEvent("ready", "en-US"), SpeechEvent("command", "left"),
                           SpeechEvent("command", "reverse")]
        assert voice.is_running
    finally:
        voice.stop()
    assert not voice.is_running
    assert voice.poll() == ()
