# p10_Zoetrope

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

D5 toggles the motor, D4 reverses it, and A0 controls the D9 PWM speed. The existing ideal H-bridge models the logic and motor outputs, with a separate 9 V source. Select and verify a physical driver's footprint and pin mapping before fabricating a board.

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
- [Bourns 3386 trimmer](https://www.bourns.com/docs/product-datasheets/3386.pdf)

The original source headers and attribution are preserved in the code folder.
