# p05_ServoMoodIndicator

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

The A0 potentiometer controls a servo on D9. The Serial Monitor shows the raw ADC value and requested 0–179 degree angle. The two 100 µF bypass capacitors are across the supply rails. Use a suitable regulated servo supply with a common ground in a physical prototype.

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
- [Bourns 3386 trimmer](https://www.bourns.com/docs/product-datasheets/3386.pdf)
- [Panasonic EEU-FR1E101 bypass capacitor dimensions](https://industrial.panasonic.com/ww/products/pt/aluminum-cap-lead/models/EEUFR1E101)

The original source headers and attribution are preserved in the code folder.

The IDE opens `code/simulab/sketch.ino`, which uses a quoted include to load the project-local library. The original Arduino sketch is alongside it under `code/`. Library notices are in this folder.
