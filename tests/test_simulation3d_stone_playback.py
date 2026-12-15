"""@brief Verify that opposing commands retarget a stone door without jumping."""

import pytest

from simulab_desktop.simulation3d.stone_gate_playback import StoneGateFrame, StoneGatePlayback


def test_stone_door_reverses_from_its_visible_position():
    gate = StoneGatePlayback()
    gate.start(0.)
    gate.command("open", 5.)
    halfway = gate.controls(6.1).opening
    assert halfway == pytest.approx(.5)
    gate.command("close", 6.1)
    assert gate.controls(6.1) == StoneGateFrame(halfway, "close")
    assert gate.controls(7.21) == StoneGateFrame(0.)

    gate.command("open", 8.)
    gate.command("close", 8.)
    assert gate.controls(20.) == StoneGateFrame(0.)
