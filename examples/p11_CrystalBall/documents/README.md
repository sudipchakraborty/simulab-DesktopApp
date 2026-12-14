# p11_CrystalBall

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

Toggle D6 to select a reply on the 16×2 LCD. The latching switch reproduces the tilt switch contact. A fixed voltage divider sets LCD contrast in this schematic. The kit uses an adjustable 10 kΩ potentiometer for contrast.

Open this lesson under **File → Example**. Press **Run Code** to run the supplied sketch. SimuLab uses the bundled build when its code and board match.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → Create PCB from Simulation** to generate the carrier. In PCB Design, review placement, run DRC, and use **Fabrication → Gerber + Drill**. The assigned connectors use the terminal labels and pin map in PCB Design.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.

The IDE opens `code/simulab/sketch.ino`, which uses a quoted include to load the project-local library. The original Arduino sketch is alongside it under `code/`. Library notices are in this folder.
