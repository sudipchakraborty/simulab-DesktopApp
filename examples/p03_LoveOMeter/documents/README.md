# p03_LoveOMeter

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

Adjust the TMP36 temperature. The sketch prints ADC value, volts, and degrees Celsius and steps through the three LEDs above its 20 °C baseline.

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
- [Analog Devices TMP36](https://www.analog.com/media/en/technical-documentation/data-sheets/TMP35_36_37.pdf)

The original source headers and attribution are preserved in the code folder.
