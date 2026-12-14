# VirtualColorMixer

Arduino IDE examples · 04.Communication · SimuLab simulation

The potentiometers on A0, A1, and A2 control the red, green, and blue values printed as a comma-separated line. The Processing or Max/MSP companion in the source displays the changing color.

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
- [Bourns 3386 trimmer](https://www.bourns.com/docs/product-datasheets/3386.pdf)

The original source headers and attribution are preserved in the code folder.
