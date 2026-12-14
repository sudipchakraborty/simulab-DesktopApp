# p09_MotorizedPinwheel

Arduino IDE examples · 10.StarterKit_BasicKit · SimuLab simulation

Press the D2 pushbutton to start the motor and release it to stop powering it. D9 drives the IRF520 gate. The motor draws from a separate 9 V source with a common ground. The 1N4007 returns the winding current to the motor supply briefly after switch-off, with its banded cathode toward positive. The simulation estimates current, flyback decay and rotor speed with a nominal 9 V motor and ideal supply. It omits battery sag, diode recovery, MOSFET heating and breakdown. The IRF520 resistance is specified at 10 V gate drive. For a physical prototype, use a motor rated for the supply and verify the stall current and gate drive.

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
- [Vishay IRF520 MOSFET datasheet](https://www.vishay.com/docs/91017/irf520.pdf)
- [Vishay 1N4007 rectifier datasheet](https://www.vishay.com/docs/88503/1n4001.pdf)

The original source headers and attribution are preserved in the code folder.
