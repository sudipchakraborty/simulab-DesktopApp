# Ping

Arduino IDE examples · 06.Sensors · SimuLab simulation

The PING))) rangefinder shares one trigger and echo line on D7. Change Target distance in Properties and compare the inches and centimetres printed in Serial Monitor.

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
- [Parallax PING))) documentation](https://www.parallax.com/product/ping-ultrasonic-distance-sensor/)

The original source headers and attribution are preserved in the code folder.
