# Fade PCB verification

`schematics/Fade.simulab-pcb.json` opens the adjacent 110 × 85 mm two-layer board in SimuLab. The board carries an Arduino Uno Rev3 and a current-limited indicator on D9 for observing PWM. The manifest records the package and logical-pin mapping for every part.

KiCad 10.0.8 reported zero design-rule violations and zero unconnected items on the distributed board. The SimuLab routing check also reported zero airwires. The PCB PDF is a layout reference. Use the Gerber and Excellon files under `documents/gerber` for a fabrication preview, including review of carrier fit, header orientation, and assembly clearance against the actual parts.

The export contains both copper, solder-mask, silkscreen, and paste layers, the board outline, an Excellon drill file, and the Gerber job file. Use **PCB Design → Fabrication → Gerber + Drill** to regenerate the package after edits. Re-run the board check before using a revised layout.
