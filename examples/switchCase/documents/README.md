# switchCase

Arduino IDE examples · 05.Control · SimuLab simulation

A photoresistor and 10 kΩ pull-down provide the A0 voltage. Adjust incident light to change the dark, dim, medium, or bright message. The original four-case map expects its calibrated 0–600 ADC range.

Open this lesson from **File → Example → Arduino IDE**. Press **Run Code** to compile and run the sketch.

Serial Monitor uses **9600 baud** for this sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → PCB Design** to generate the carrier, then review its placement, run DRC, and export **Fabrication → Gerber + Drill**.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.
