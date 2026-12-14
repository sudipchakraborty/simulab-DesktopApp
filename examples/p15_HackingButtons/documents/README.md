# p15_HackingButtons

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

The original sketch pulses D2 through 220 Ω. The 4N35 closes its isolated output for 15 milliseconds, then waits 21 seconds. A separate 4.5 V supply and LED demonstrate the external button circuit. The green dot in the 4N35 symbol holds each pulse briefly so it remains visible. A physical version can use the switch contacts on a suitable battery-powered device.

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
- [Vishay 4N35 optocoupler datasheet](https://www.vishay.com/docs/81181/4n35.pdf)

The original source headers and attribution are preserved in the code folder.
