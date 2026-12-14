# p13_TouchSensorLamp

Arduino IDE examples · 10.StarterKit_BasicKit · Hardware required

The source requires the CapacitiveSensor library and a touch electrode connected to the D2 sense node. D4 energizes it through 1 MΩ, and D12 drives the lamp LED. The current simulator does not model finger capacitance at the electrode.

Serial Monitor uses **9600 baud** for this sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

A custom carrier is optional for this lesson. Follow the original hardware requirements before planning a prototype.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.

The IDE opens `code/simulab/sketch.ino`, which uses a quoted include to load the project-local library. The original Arduino sketch is alongside it under `code/`. Library notices are in this folder.
