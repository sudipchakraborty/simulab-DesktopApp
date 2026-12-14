# Midi

Arduino IDE examples · 04.Communication · Hardware required

The sketch writes MIDI note messages at 31,250 baud on the Uno's D1 TX pin. Hearing the notes requires a MIDI output interface and a MIDI synthesizer. The Serial Monitor does not decode MIDI or synthesize sound for this circuit.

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
