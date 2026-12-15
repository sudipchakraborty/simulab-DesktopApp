"""@brief Check the stone door's two-hand camera gesture independent of hardware."""

from dataclasses import replace

import pytest

from simulab_desktop.simulation3d.stone_gestures import TwoHandSeparation
from simulab_desktop.simulation3d.vision import Landmark


def _hand(center_x, center_y, *, palm_scale=1., aspect=1.):
    points = [Landmark(center_x, center_y)] * 21
    for index, x, y in ((0, 0., .035), (5, -.04, -.035), (9, -.01, -.035),
                        (13, .015, -.035), (17, .04, -.03)):
        points[index] = Landmark(center_x + x * palm_scale, center_y + y * palm_scale / aspect)
    return tuple(points)


def _hands(separation, *, palm_scale=1., aspect=1., vertical=False):
    if vertical:
        return tuple(_hand(.5, .5 + side * separation / (2. * aspect), palm_scale=palm_scale, aspect=aspect)
                     for side in (-1, 1))
    return tuple(_hand(.5 + side * separation / 2., .5, palm_scale=palm_scale, aspect=aspect)
                 for side in (-1, 1))


def test_open_and_close_after_dwell_without_repeating_the_held_pose():
    gesture = TwoHandSeparation()
    far, near = _hands(.46), _hands(.13)

    assert gesture.observe(far, 0.) is None
    assert gesture.observe(far[::-1], .12) is None
    assert gesture.observe(far, .24) == "open"
    assert gesture.observe(far, .36) is None
    assert gesture.observe(near, .48) is None
    assert gesture.observe(near, .72) == "close"
    assert gesture.observe(near[::-1], .84) is None


def test_missing_hand_drops_pending_hold_and_leaves_last_command_latched():
    gesture = TwoHandSeparation()
    near = _hands(.13)

    assert gesture.observe(near, 0.) is None
    assert gesture.observe(near[:1], .16) is None
    assert gesture.observe(near, .28) is None
    assert gesture.observe(near, .40) is None
    assert gesture.observe(near, .52) == "close"
    assert gesture.observe((), .64) is None
    assert gesture.observe(near, .76) is None
    assert gesture.observe(near, 1.) is None

    gesture.reset()
    assert gesture.observe(near, 1.12) is None
    assert gesture.observe(near, 1.36) == "close"


def test_gap_and_neutral_hand_positions_prevent_false_transitions():
    gesture = TwoHandSeparation()
    far, neutral = _hands(.46), _hands(.26)

    assert gesture.observe(far, 0.) is None
    assert gesture.observe(far, .45) is None
    assert gesture.observe(far, .69) == "open"
    assert gesture.observe(neutral, .80) is None
    assert gesture.observe(far, .92) is None
    assert gesture.observe(far, 1.16) is None
    assert gesture.observe(neutral, 1.28) is None
    assert gesture.observe(neutral, 1.52) is None
    assert gesture.observe(far, 1.64) is None
    assert gesture.observe(far, 1.88) == "open"


@pytest.mark.parametrize("aspect,vertical,palm_scale", ((1., False, .66), (.75, True, 1.), (.75, False, 1.45)))
def test_thresholds_scale_with_palm_size_and_correct_for_image_aspect(aspect, vertical, palm_scale):
    gesture = TwoHandSeparation()
    far = _hands(.46 * palm_scale, palm_scale=palm_scale, aspect=aspect, vertical=vertical)
    near = _hands(.13 * palm_scale, palm_scale=palm_scale, aspect=aspect, vertical=vertical)

    assert gesture.observe(far, 0., image_height_over_width=aspect) is None
    assert gesture.observe(far, .24, image_height_over_width=aspect) == "open"
    assert gesture.observe(near, .36, image_height_over_width=aspect) is None
    assert gesture.observe(near, .60, image_height_over_width=aspect) == "close"


def test_low_confidence_cropped_or_duplicate_hands_are_ignored():
    left, right = _hands(.13)
    partial = list(left)
    partial[8] = replace(partial[8], x=-.01)
    obscured = list(left)
    obscured[9] = replace(obscured[9], visibility=.2)
    degenerate = (Landmark(.44, .5),) * 21
    different_depth = _hand(.44, .5, palm_scale=.35)

    for hands in ((partial, right), (obscured, right), (left, left), (left, right, right),
                  (degenerate, right), (different_depth, right)):
        gesture = TwoHandSeparation()
        assert gesture.observe(hands, 0.) is None
        assert gesture.observe(hands, .24) is None
