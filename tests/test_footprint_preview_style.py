"""Verify footprint colors persist and leave native KiCad plot geometry intact."""

from simulab_desktop.footprints.preview_style import (FootprintPreviewColors, FootprintPreviewPreferences,
                                                     colorize_kicad_preview)


def test_ki_cad_preview_colors_preserve_stroke_width_and_drill(tmp_path):
    preferences = FootprintPreviewPreferences(tmp_path)
    assert preferences.get("led") == FootprintPreviewColors()
    colors = FootprintPreviewColors(copper="#25c0a0", outline="#e14a73")
    preferences.save("led", colors)
    assert FootprintPreviewPreferences(tmp_path).get("led") == colors
    assert preferences.get("resistor") == FootprintPreviewColors()

    svg = (b'<svg viewBox="0 0 10 5"><circle cx="1" r="2" style="fill:#C83434; stroke:none"/>'
           b'<circle cx="1" r="0.5" style="fill:#FFFFFF; stroke:none"/>'
           b'<path stroke="#F2EDA1" style="stroke-width:0.14" d="M1,2 L3,4"/></svg>')
    rendered = colorize_kicad_preview(svg, colors)
    assert rendered == svg.replace(b"#C83434", b"#25c0a0").replace(b"#F2EDA1", b"#e14a73")
