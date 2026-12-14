# Fade

Arduino IDE examples · 01.Basics · SimuLab simulation

D9 PWM sweeps the current-limited LED brightness.

Open this lesson from **File → Example → Arduino IDE**. Press **Run Code** to compile and run the sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

Open the routed carrier from **Tools → PCB Design**. The included board passed KiCad design-rule and connectivity checks. [PCB verification](PCB%20verification.md)

Use the included layout PDF for review and the Gerber and drill package for fabrication preview. Re-run the board check and **Fabrication → Gerber + Drill** after layout changes. [Layout PDF](Fade%20PCB.pdf) · [Gerber and drill files](gerber/)

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.
