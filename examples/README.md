# Arduino IDE examples for SimuLab Desktop

Open **File → Example** and pick the Arduino IDE category and project. SimuLab opens the circuit as a learner copy with the sketch in Code. Use **Run Code** to start one of the 69 simulations immediately with its bundled firmware. Editing the source or switching boards uses the Arduino compiler when you run again. The 12 **Hardware required** entries include the original sketch and a setup note for features such as native USB HID, additional AVR UARTs, or a physical peripheral.

Each project contains its `code`, `schematics`, and `documents` folders. The README names the expected board, connections or controls when relevant, and the PCB status. The schematic PDF is a drawing of the SimuLab circuit or the hardware reference sheet. Stock library references include the original Arduino tutorials and appropriate device documentation.

The 57 projects with PCB starter settings can open an independent PCB copy through **Service → Open Linked PCB**. In PCB Design, review component packages and wiring before generating a prototype. Run KiCad's design-rule check, then use **Fabrication → Gerber + Drill**. The routed Blink and Fade carriers each include a PCB PDF, verification details, and their Gerber and Excellon drill files.

The examples were imported from Arduino IDE 2.3.10. The [Arduino IDE example source](https://github.com/arduino/arduino-examples) publishes the collection under its [CC0 dedication](https://github.com/arduino/arduino-examples/blob/main/LICENSE.txt). The original sketch headers and attribution are preserved. The [Arduino tutorials](https://docs.arduino.cc/built-in-examples/) provide the upstream lesson instructions. Project-local libraries carry their own notices in `documents`.

Maintainers can rebuild the package folders with `scripts/import_arduino_examples.py` against the local Arduino IDE `resources/Examples` directory. Pass `--libraries` with the prepared folders for the starter libraries. The importer retains a known firmware build when its source and board still match. See [Arduino AVR example firmware](ARDUINO-AVR-FIRMWARE.md) for build inputs and provenance.
