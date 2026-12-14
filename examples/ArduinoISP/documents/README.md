# ArduinoISP

Arduino IDE examples · 11.ArduinoISP · Hardware required

The Uno can emit the programmer status signals, but the lesson requires a second AVR as the ISP target and a host programmer client. The programmer uses D10 for target reset and the Uno hardware SPI signals on D11, D12 and D13. SimuLab does not provide an emulated second AVR target with ISP support.

Serial Monitor uses **19200 baud** for this sketch.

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
