"""@brief Verify scene sound playback can be cancelled and replayed."""

from types import SimpleNamespace
from unittest.mock import Mock, call
import wave

from simulab_desktop.paths import resource_path
from simulab_desktop.ui import simulation3d_audio


def test_puppy_bark_can_stop_and_play_again(monkeypatch):
    playback = Mock()
    monkeypatch.setattr(simulation3d_audio, "winsound", SimpleNamespace(
        PlaySound=playback, SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4,
    ))
    path = resource_path("simulation3d", "audio", "puppy-bark.wav")
    with wave.open(str(path)) as sample:
        assert sample.getnframes() > 0

    sound = simulation3d_audio.WaveSoundPlayer(path)
    sound.stop()
    assert sound.play()
    sound.stop()
    sound.stop()
    assert sound.play()
    sound.stop()

    assert playback.call_args_list == [call(str(path), 7), call(None, 0), call(str(path), 7), call(None, 0)]


def test_stone_door_effects_are_distinct_pcm_clips_for_a_full_move():
    clips = []
    for direction in ("open", "close"):
        path = resource_path("simulation3d", "audio", f"stone-door-{direction}.wav")
        with wave.open(str(path)) as sample:
            assert sample.getcomptype() == "NONE"
            assert sample.getnchannels() == 1
            assert sample.getsampwidth() == 2
            assert sample.getnframes() / sample.getframerate() == 2.2
            clips.append(sample.readframes(sample.getnframes()))

    assert all(any(clip) for clip in clips)
    assert clips[0] != clips[1]
