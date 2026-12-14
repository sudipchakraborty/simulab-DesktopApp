# ADXL3xx

Arduino IDE examples · 06.Sensors · SimuLab simulation

Adjust X, Y, and Z acceleration in the breakout's Properties and compare the three ADC readings in Serial Monitor. This lab powers a regulated breakout from the 5 V rail. The original A4/A5 software power pins stay unconnected.

Open this lesson from **File → Example → Arduino IDE**. Press **Run Code** to compile and run the sketch.

Serial Monitor uses **9600 baud** for this sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

The parts have catalog pin mappings and a PCB starter. Use **Tools → Create PCB from Simulation** to generate the carrier. In PCB Design, review placement, run DRC, and use **Fabrication → Gerber + Drill**. The assigned header is a cable connection. Follow the labeled sensor terminals and the pin map in PCB Design.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino UNO R3 pinout](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)
- [Adafruit regulated ADXL335 wiring](https://learn.adafruit.com/adafruit-analog-accelerometer-breakouts/arduino-wiring)

The original source headers and attribution are preserved in the code folder.
