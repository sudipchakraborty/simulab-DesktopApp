"""@brief Verify phrase recognition boundaries and live utterance assembly."""

import pytest

from simulab_desktop.simulation3d.stone_speech import _PhraseBuffer, stone_door_command


@pytest.mark.parametrize(("spoken", "command"), [
    ("চি চিং ফাঁক!", "open"),
    ("চিচিং বন্ধ।", "close"),
    ("ছি চেইং বন্ধ", "close"),
    ("সেই চেইং বন্ধ", "close"),
    ("Chi ching fakh", "open"),
    ("Chi ching bondh", "close"),
    ("Chi ching bondg", "close"),
    ("বন্ধ", None),
    ("সেই চেইন বন্ধ", None),
    ("চি চিং", None),
    ("দরজা খুলতে চিচিং ফাঁক বলুন", None),
    ("চিচিং ফাঁক, চিচিং বন্ধ", None),
])
def test_stone_voice_recognizes_only_complete_commands(spoken, command):
    assert stone_door_command(spoken) == command


def test_stone_voice_retains_utterance_boundaries_and_ignores_isolated_noise():
    buffer = _PhraseBuffer()
    for _ in range(9):
        assert buffer.receive(b" ", False) is None
    assert buffer.receive(b"!", True) is None
    for _ in range(18):
        assert buffer.receive(b" ", False) is None
    for _ in range(6):
        assert buffer.receive(b"a", True) is None
    for _ in range(17):
        assert buffer.receive(b" ", False) is None
    assert buffer.receive(b" ", False) == b" " * 6 + b"a" * 6 + b" " * 18
