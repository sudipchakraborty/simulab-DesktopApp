"""@brief Exercise the sliding gate's scene-clock motion and face rearm behavior."""

from math import inf, nextafter

import pytest

from simulab_desktop.simulation3d.gate_playback import GateControls, GatePlayback


def test_gate_opens_holds_three_seconds_and_closes_on_scene_time():
    gate = GatePlayback()
    gate.observe_face(False, 0.)
    assert gate.controls(0.) == GateControls(0., "Waiting for a registered face")

    gate.observe_face(True, 0.)
    assert gate.controls(0.) == GateControls(0., "Opening gate")
    assert gate.controls(.6) == GateControls(.5, "Opening gate")
    assert gate.controls(1.2) == GateControls(1., "Gate open")
    assert gate.controls(nextafter(4.2, -inf)) == GateControls(1., "Gate open")
    assert gate.controls(4.2) == GateControls(1., "Closing gate")
    assert gate.controls(4.8).opening == pytest.approx(.5)
    assert gate.controls(5.4) == GateControls(0., "Step out of view to rearm")


def test_persistent_match_and_short_camera_gap_cannot_reopen_gate():
    gate = GatePlayback()
    gate.observe_face(True, 1.)
    for seconds in (2., 5., 100.):
        gate.observe_face(True, seconds)
    assert gate.controls(100.).opening == 0.

    gate.observe_face(False, 101.)
    gate.observe_face(True, 101.3)
    assert gate.controls(101.9).opening == 0.

    gate.observe_face(False, 102.)
    assert gate.controls(102.5).status == "Waiting for a registered face"
    gate.observe_face(True, 102.5)
    assert gate.controls(103.1).opening == pytest.approx(.5)


def test_match_during_an_open_cycle_does_not_queue_another_cycle():
    gate = GatePlayback()
    gate.observe_face(True, 0.)
    gate.observe_face(False, 1.)
    gate.observe_face(True, 2.)
    assert gate.controls(2.).opening == 1.
    gate.observe_face(True, 8.)
    assert gate.controls(8.) == GateControls(0., "Step out of view to rearm")


def test_camera_stop_clears_face_presence_and_scene_stop_resets_motion():
    gate = GatePlayback(open_seconds=2., hold_seconds=1., close_seconds=2.)
    gate.observe_face(True, 1.)
    gate.vision_lost()
    assert gate.controls(2.).opening == .5
    assert gate.controls(4.).status == "Closing gate"
    assert gate.controls(6.) == GateControls(0., "Waiting for a registered face")

    gate.observe_face(True, 6.)
    assert gate.controls(7.).opening == .5
    gate.reset()
    assert gate.controls(0.) == GateControls(0., "Waiting for a registered face")
    gate.observe_face(True, 0.)
    assert gate.controls(1.).opening == .5
