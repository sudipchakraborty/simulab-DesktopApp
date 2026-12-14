/** @file Simulator-independent behavioral regression tests for the native parts library. */
import assert from "node:assert/strict";
import test from "node:test";
import { MatrixKeypad, Rs485, ShiftRegister, temperatureSensor, transistor } from "../src/simulab_desktop/runtime/part-electrical.mjs";
import { MatrixPanel, PassiveLedMatrix, sevenSegment } from "../src/simulab_desktop/runtime/part-displays.mjs";
import { I2sMicrophone, I2sSink, Speaker, activeBuzzer } from "../src/simulab_desktop/runtime/part-audio.mjs";
import { SpiCard } from "../src/simulab_desktop/runtime/part-storage.mjs";

test("opposite display polarities and keypad closures", () => {
  const pins = { COM: 5, A: 0, B: 5, DP: 0 };
  assert.equal(sevenSegment(true).update(0, pins).values.segments, "A,DP");
  assert.equal(sevenSegment(false).update(0, pins).values.segments, "");
  assert.equal(sevenSegment(false).update(0, { COM: 0, C: 5 }).values.segments, "C");
  assert.deepEqual(new MatrixKeypad("1#D").update().contacts, [["R1", "C1"], ["R4", "C3"], ["R4", "C4"]]);
});

test("passive matrix retains momentary forward-biased pixels through a scan", () => {
  const matrix = new PassiveLedMatrix(8);
  assert.equal(matrix.update(0, { R2: 0, C3: 5 }).values.pixels.includes("1"), false);
  assert.equal(matrix.update(10, { R2: 5, C3: 0 }).values.pixels.split("/")[1], "00100000");
  const frame = matrix.update(100, { R8: 3.3, C7: 0, C8: null }).values.pixels.split("/");
  assert.equal(frame[1], "00100000");
  assert.equal(frame[7], "00000010");
  assert.equal(matrix.update(30_099, {}).values.pixels.split("/")[7], "00000010");
  assert.equal(matrix.update(30_100, {}).values.pixels.includes("1"), false);
  matrix.update(30_101, { R2: 5, C3: 0 });
  assert.equal(matrix.update(0, {}).values.pixels.includes("1"), false);
});

test("CD4094 samples CLK, latches, provides both cascade phases, and releases disabled outputs", () => {
  const chip = new ShiftRegister();
  const pins = { VCC: 5, GND: 0, DATA: 0, STR: 0, CLK: 0, OE: 0 };
  chip.update(0, pins);
  let values;
  for (const bit of [1, 0, 1, 0, 0, 1, 0, 1]) {
    pins.DATA = bit * 5;
    values = chip.update(1, { ...pins, CLK: 5 });
    chip.update(2, pins);
  }
  assert.equal(values.values.shift, 0xa5);
  assert.equal(values.outputs.Q1, undefined);
  assert.equal(values.outputs.QS, 5);
  assert.equal(values.outputs.QS_PRIME, 0);
  const output = chip.update(3, { ...pins, STR: 5, OE: 5 });
  assert.equal(output.values.latched, 0xa5);
  assert.equal(output.outputs.QS_PRIME, 5);
  assert.equal(output.outputs.Q1, 5);
  assert.equal(output.outputs.Q2, 0);
});

test("MAX485 differentiates A/B and the LM35 and BJT saturate only in their modeled range", () => {
  const driver = new Rs485(), receiver = new Rs485();
  const supply = { VCC: 5, GND: 0 };
  for (const tx of [0, 1]) {
    const signal = driver.update(0, { ...supply, DE: 5, DI: tx * 5, RE: 5 });
    const output = receiver.update(1, { ...supply, ...signal.outputs, DE: 0, RE: 0 });
    assert.equal(output.outputs.RO, tx * 5);
  }
  assert.equal(temperatureSensor(32).update(0, supply).outputs.OUT, 0.32);
  assert.equal(temperatureSensor(32).update(0, { GND: 0 }).outputs.OUT, null);
  assert.deepEqual(transistor(false).update(0, { B: 0.8, E: 0 }).contacts, [["C", "E"]]);
  assert.deepEqual(transistor(true).update(0, { B: 4.4, E: 5 }).contacts, []);
  assert.deepEqual(transistor(true).update(0, { B: 4, E: 5 }).contacts, [["C", "E"]]);
});

test("HUB75E separates upper/lower RGB; HUB12 uses inverted interleaved data and active-high OE", () => {
  const color = new MatrixPanel(true);
  const rails = { VCC: 5, GND: 0, A: 5, B: 0, C: 0, D: 0, E: 0, CLK: 0, LAT: 0 };
  const redBlue = { ...rails, R1: 5, G1: 0, B1: 0, R2: 0, G2: 0, B2: 5, OE: 5 };
  color.update(0, redBlue);
  for (let column = 0; column < 64; column++) {
    color.update(1, { ...redBlue, CLK: 5 });
    color.update(2, redBlue);
  }
  color.update(3, { ...redBlue, LAT: 5 });
  const rgb = color.update(4, { ...redBlue, OE: 0 }).values.pixels.split("/");
  assert.equal(rgb[1], "1".repeat(64));
  assert.equal(rgb[33], "4".repeat(64));
  const mono = new MatrixPanel(false);
  mono.update(0, { ...rails, OE: 0 });
  for (let group = 0; group < 4; group++)
    for (const byte of [255, 255, 255, 0xe7]) mono.shiftByte(byte);
  mono.update(1, { ...rails, LAT: 5, OE: 0 });
  const pixels = mono.update(2, { ...rails, OE: 5 }).values.pixels.split("/");
  assert.equal(pixels[1], "00011000".repeat(4));
  assert.equal(pixels[5], "0".repeat(32));
});

test("I²S decodes real bit transitions and reports differential speaker signal", () => {
  const sink = new I2sSink();
  const pins = { VIN: 5, GND: 0, SD: 5, LRCLK: 0, BCLK: 0, DIN: 0 };
  sink.update(0, pins);
  sink.update(1, { ...pins, BCLK: 5 });
  let result;
  for (let bit = 15; bit >= 0; bit--) {
    const signal = { ...pins, LRCLK: bit === 0 ? 5 : 0, DIN: ((0x6000 >> bit) & 1) * 5 };
    sink.update(2, signal);
    result = sink.update(3, { ...signal, BCLK: 5 });
  }
  assert.equal(result.values.left, 0.75);
  assert.equal(result.values.samples, 1);
  const load = new Speaker(8);
  assert.equal(load.update(4, { POS: result.outputs.SPK_POS, NEG: result.outputs.SPK_NEG }).values.voltageV, 1.875);
  assert.equal(activeBuzzer(2100).update(0, { POS: 5, NEG: 0 }).values.frequencyHz, 2100);
  assert.equal(activeBuzzer(2100).update(0, { POS: 0, NEG: 5 }).values.frequencyHz, 0);
  const mic = new I2sMicrophone(440, 0.5);
  const inputs = { VDD: 3.3, GND: 0, BCLK: 0, LRCLK: 0, SEL: 0 };
  mic.update(0, inputs);
  mic.update(600, { ...inputs, BCLK: 3.3 });
  assert.equal(mic.update(650, inputs).outputs.DOUT, null);
  mic.update(700, { ...inputs, BCLK: 3.3 });
  assert.equal(mic.update(750, inputs).outputs.DOUT, 0);
});

test("SD SPI GPIO mode samples the correct MISO bit and validates the command token", () => {
  const card = new SpiCard();
  const rails = { VCC: 3.3, GND: 0, CS: 0, SCK: 0, MOSI: 3.3 };
  let time = 0;
  card.update(time++, { ...rails, CS: 3.3 });
  card.update(time++, rails);
  const transfer = outgoing => {
    let received = 0;
    for (let bit = 7; bit >= 0; bit--) {
      const p = { ...rails, MOSI: (outgoing >> bit & 1) * 3.3 };
      const r = card.update(time++, p);
      received = (received << 1) | (r.outputs.MISO > 2 ? 1 : 0);
      card.update(time++, { ...p, SCK: 3.3 });
      card.update(time++, p);
    }
    return received;
  };
  for (const value of [0x40, 0, 0, 0, 0, 0x95]) assert.equal(transfer(value), 255);
  assert.equal(transfer(255), 1);
  assert.equal(card.update(time++, { ...rails, CS: 3.3 }).outputs.MISO, undefined);
});
