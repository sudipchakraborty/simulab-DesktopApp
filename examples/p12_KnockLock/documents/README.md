# p12_KnockLock

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

Run and press D2 to lock the box, then wait for the servo. Double-click the piezo disc three times with a brief pause between taps. Each 0.25 V pulse falls within the original ADC window (greater than 10 and less than 100). Watch the valid knock count in Serial Monitor and the D9 servo unlock. The PCB starter uses the Panasonic EEU-FR1E101 bypass capacitor with its positive lead on 5 V.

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
- [Panasonic EEU-FR1E101 bypass capacitor dimensions](https://industrial.panasonic.com/ww/products/pt/aluminum-cap-lead/models/EEUFR1E101)

The original source headers and attribution are preserved in the code folder.

The IDE opens `code/simulab/sketch.ino`, which uses a quoted include to load the project-local library. The original Arduino sketch is alongside it under `code/`. Library notices are in this folder.
