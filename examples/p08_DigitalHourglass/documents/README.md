# p08_DigitalHourglass

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

Use the Latched Toggle as the electrical equivalent of the physical D8 tilt switch. The source turns on one LED per ten minutes and clears the group when the switch changes. The official sketch intentionally leaves the end-of-hour behavior unfinished.

Open this lesson from **File → Example → Arduino IDE**. Press **Run Code** to compile and run the sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → PCB Design** to generate the carrier, then review its placement, run DRC, and export **Fabrication → Gerber + Drill**.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.
