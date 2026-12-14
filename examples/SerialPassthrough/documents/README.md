# SerialPassthrough

Arduino IDE examples · 04.Communication · Hardware required

The sketch bridges Serial and Serial1. The original lesson shows boards with a separate native USB serial interface, such as the Arduino Micro. A Mega can use UART0 and UART1 with the same sketch, but SimuLab's AVR runtime instantiates UART0 only.

Serial Monitor uses **9600 baud** for this sketch.

## Project files

- `code/` contains the Arduino sketch and applicable source companions.
- `schematics/` contains the SimuLab workspace and any prepared PCB files.
- `documents/Schematic.pdf` is the SimuLab schematic for the lesson.

## PCB

A custom carrier is optional for this lesson. Follow the original hardware requirements before planning a prototype.

## References

- [Arduino built-in examples](https://docs.arduino.cc/built-in-examples/)
- [Arduino examples source and CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt)
- [Arduino Mega 2560 Rev3 pinout](https://docs.arduino.cc/resources/pinouts/A000067-full-pinout.pdf)

The original source headers and attribution are preserved in the code folder.
