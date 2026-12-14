# Memsic2125

Arduino IDE examples · 06.Sensors · SimuLab simulation

Adjust the two acceleration settings in Properties. The sketch measures the modeled 100 Hz high pulse widths on D2 and D3 and reports both axes in milli-g. The module's temperature output is unused.

Open this lesson from **File → Example → Arduino IDE**. Press **Run Code** to compile and run the sketch.

Serial Monitor uses **9600 baud** for this sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → Create PCB from Simulation** to generate the carrier. In PCB Design, review placement, run DRC, and use **Fabrication → Gerber + Drill**. The assigned header is a cable connection. Follow the labeled sensor terminals and the pin map in PCB Design.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)
- [Parallax 28017 documentation](https://www.parallax.com/package/memsic-2125-dual-axis-accelerometer-downloads/)

The original source headers and attribution are preserved in the code folder.
