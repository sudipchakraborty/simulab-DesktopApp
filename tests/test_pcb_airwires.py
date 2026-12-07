"""Verify the PCB screen overlay follows the vector plot and its View setting."""

import pytest

from simulab_desktop.pcb.kicad import BoardAirwires
from simulab_desktop.ui.pcb_widgets import BoardPreview


def test_airwires_align_with_the_mirrored_plot_and_can_be_hidden(qtbot):
    preview = BoardPreview()
    qtbot.addWidget(preview)
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="61mm" height="41mm" viewBox="-0.5 -0.5 61 41">'
           b'<rect x="0" y="0" width="60" height="40"/></svg>')
    data = BoardAirwires((40, 80), (((50, 90), (65, 105)),))

    for mirror, start, finish in ((False, 10.5, 25.5), (True, 50.5, 35.5)):
        preview.set_plot(svg, airwires=data, mirror=mirror)
        overlay = preview._airwire_item
        assert overlay.isVisible()
        size = preview.scene().sceneRect().size()
        path = overlay.path()
        assert path.elementAt(0).x == pytest.approx(start * size.width() / 61)
        assert path.elementAt(1).x == pytest.approx(finish * size.width() / 61)
        assert path.elementAt(0).y == pytest.approx(10.5 * size.height() / 41)
        assert path.elementAt(1).y == pytest.approx(25.5 * size.height() / 41)

    preview.set_airwires_visible(False)
    assert not overlay.isVisible()
    preview.set_plot(svg, airwires=data)
    assert not preview._airwire_item.isVisible()
    preview.set_airwires_visible(True)
    assert preview._airwire_item.isVisible()
    preview.clear_plot()
    assert not preview.scene().items() and preview._airwire_item is None
