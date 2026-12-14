# RowColumnScanning

Arduino IDE examples · 07.Display · SimuLab simulation

Adjust the A0 and A1 potentiometer wipers to move the scanned red dot. Matching labels identify electrically joined nets. The Lumex LDM-24488NI has row anodes and column cathodes. A 220 Ω resistor on each column limits physical LED current. The display shows the GPIO scan pulses with a short persistence so the dot stays visible.

Open this lesson under **File → Example**. Press **Run Code** to run the supplied sketch. SimuLab uses the bundled build when its code and board match.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → Create PCB from Simulation** to generate the carrier. In PCB Design, review placement, run DRC, and use **Fabrication → Gerber + Drill**.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)
- [Lumex LDM-24488NI datasheet](https://www.lumex.com/datasheet/files/LDM-24488NI.pdf)
- [Bourns 3386 trimmer](https://www.bourns.com/docs/product-datasheets/3386.pdf)

The original source headers and attribution are preserved in the code folder.
