# Knock

Arduino IDE examples · 06.Sensors · SimuLab simulation

Run the sketch and double-click the piezo disc (or right-click and choose Tap piezo pickup). Each 1.25 V damped pulse crosses the original ADC threshold of 100, prints Knock! and toggles D13. The 1 MΩ shunt brings A0 to ground between taps.

Open this lesson under **File → Example**. Press **Run Code** to run the supplied sketch. SimuLab uses the bundled build when its code and board match.

Serial Monitor uses **9600 baud** for this sketch.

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
