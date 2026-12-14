/** @file Bind the installed native catalog and reusable behavioral models to the circuit engine. */
import { readFileSync } from "node:fs";
import { catalog } from "../resources/engine.mjs";
import { ledParameters, validateLedParameters } from "./led-behavior.mjs";
import { I2sMicrophone, I2sSink, Speaker, activeBuzzer } from "./part-audio.mjs";
import { CharacterLcd, MatrixPanel, PassiveLedMatrix, sevenSegment } from "./part-displays.mjs";
import { MatrixKeypad, PiezoPickup, Rs485, ShiftRegister, analogAccelerometer, dutyCycleAccelerometer,
  optocoupler4n35, temperatureSensor, transistor, ultrasonicPing } from "./part-electrical.mjs";
import { Ds1307, Pcf8574 } from "./part-i2c.mjs";
import { SpiCard } from "./part-storage.mjs";

const entries = JSON.parse(readFileSync(new URL("../resources/desktop-catalog.json", import.meta.url), "utf8").replace(/^\uFEFF/, ""));
const resistorPresets = new Set(["resistor-220", "resistor-470", "resistor-1000"]);
export const nativeKinds = new Set(Object.keys(entries).filter(kind => !resistorPresets.has(kind)));

for (const kind of nativeKinds) {
  if (Object.hasOwn(catalog, kind)) throw new Error("Native component collides with the imported catalog: " + kind);
  catalog[kind] = entries[kind];
}

const creators = {
  lcd1602: () => new CharacterLcd(2),
  lcd1604: () => new CharacterLcd(4),
  "fnd-common-anode": () => sevenSegment(true),
  "fnd-common-cathode": () => sevenSegment(false),
  ds1307: p => new Ds1307(p.epoch),
  pcf8574t: () => new Pcf8574(),
  "keypad-4x4": p => new MatrixKeypad(p.keys),
  max98357a: () => new I2sSink(),
  "i2s-speaker": () => new I2sSink(),
  "i2s-microphone": p => new I2sMicrophone(p.toneHz, p.amplitude),
  speaker: p => new Speaker(p.impedanceOhms),
  buzzer: p => activeBuzzer(p.toneHz),
  "microsd-module": (_properties, blocks) => new SpiCard(blocks),
  lm35: p => temperatureSensor(p.temperatureC),
  tmp36: p => temperatureSensor(p.temperatureC, 0.5, 2.7, 5.5),
  "piezo-pickup": p => new PiezoPickup(p.knockVoltage),
  "adxl335-breakout": p => analogAccelerometer(p.accelerationXG, p.accelerationYG, p.accelerationZG),
  "memsic-2125": p => dutyCycleAccelerometer(p.accelerationXG, p.accelerationYG),
  "ping-ultrasonic": p => ultrasonicPing(p.distanceCm),
  "led-matrix-8x8": () => new PassiveLedMatrix(8),
  "p15-panel": () => new MatrixPanel(true),
  "p10-panel": () => new MatrixPanel(false),
  cd4094: () => new ShiftRegister(),
  "rs485-module": () => new Rs485(),
  max485: () => new Rs485(),
  bc548: () => transistor(false),
  bc557: () => transistor(true),
  "opto-4n35": optocoupler4n35,
};
const timedKinds = new Set([
  "lcd1602", "lcd1604", "max98357a", "i2s-speaker", "i2s-microphone",
  "microsd-module", "p15-panel", "p10-panel", "cd4094", "ping-ultrasonic", "memsic-2125",
  "led-matrix-8x8",
]);

/** @brief Normalize matrix keys to one stable character per physical switch. */
export function normalizeKeys(keys) {
  if (typeof keys !== "string" || !/^[0-9A-D*#]{0,16}$/.test(keys)) throw new Error("Keys must use 0–9, A–D, * or #.");
  return [...new Set(keys)].join("");
}

function number(value, min, max) {
  if (typeof value !== "number" || value < min || value > max || !Number.isFinite(value))
    throw new Error("Native model parameter must be between " + min + " and " + max + ".");
  return value;
}

/** @brief Validate the runtime parameters that are read by the model. */
export function checkedNativeProperties(part) {
  if (part.kind === "led") return { ...part.properties, ...ledParameters(part) };
  validateLedParameters(part);
  const defaults = entries[part.kind]?.defaultProperties;
  if (!defaults) return part.properties;
  const p = Object.fromEntries(Object.entries(defaults).map(([key, value]) =>
    [key, Object.hasOwn(part.properties, key) ? part.properties[key] : value]));
  if ("keys" in p) p.keys = normalizeKeys(p.keys);
  if ("epoch" in p && !(typeof p.epoch === "string" && /^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(p.epoch) && Number.isFinite(Date.parse(p.epoch))))
    throw new Error("RTC epoch must use UTC YYYY-MM-DDTHH:MM:SSZ in 2000–2099.");
  if ("temperatureC" in p) {
    const [min, max] = part.kind === "tmp36" ? [-40, 125] : [0, 150];
    number(p.temperatureC, min, max);
  }
  if ("impedanceOhms" in p) number(p.impedanceOhms, 1, 1000);
  if ("amplitude" in p) number(p.amplitude, 0, 1);
  if ("toneHz" in p) number(p.toneHz, 20, 20000);
  if ("distanceCm" in p) number(p.distanceCm, 3, 300);
  if ("knockVoltage" in p) number(p.knockVoltage, 0.05, 4.9);
  if ("wiperPercent" in p) {
    number(p.wiperPercent, 0, 100);
    number(p.resistanceOhms, 1e-6, 1e12);
  }
  if ("accelerationXG" in p) {
    const limit = part.kind === "memsic-2125" ? 2 : 3;
    number(p.accelerationXG, -limit, limit);
    number(p.accelerationYG, -limit, limit);
    if ("accelerationZG" in p) number(p.accelerationZG, -limit, limit);
  }
  return p;
}

const key = (componentId, pinId) => JSON.stringify([componentId, pinId]);

function connectedEndpoints(wires, start) {
  const neighbors = new Map();
  for (const { from, to } of wires) {
    const a = key(from.componentId, from.pinId);
    const b = key(to.componentId, to.pinId);
    if (!neighbors.has(a)) neighbors.set(a, []);
    if (!neighbors.has(b)) neighbors.set(b, []);
    neighbors.get(a).push(b);
    neighbors.get(b).push(a);
  }
  const seen = new Set([start]);
  const remaining = [start];
  while (remaining.length) {
    for (const neighbor of neighbors.get(remaining.pop()) ?? []) {
      if (seen.has(neighbor)) continue;
      seen.add(neighbor);
      remaining.push(neighbor);
    }
  }
  return seen;
}

/** @brief Per-session native model factories and logical AVR I²C routing. */
export class NativeParts {
  constructor(project) {
    this.project = project;
    this.live = new Map();
    this.bus = new Map();
    this.storage = new Map();
    this.spiRoutes = null;
  }

  factories(target) {
    this.live.clear();
    this.bus.clear();
    const result = {};
    for (const kind of new Set(this.project.components.map(part => part.kind))) {
      if (!Object.hasOwn(creators, kind)) continue;
      result[kind] = part => {
        if (kind === "microsd-module" && !this.storage.has(part.id)) this.storage.set(part.id, new Map());
        const model = creators[kind](checkedNativeProperties(part), this.storage.get(part.id));
        this.live.set(part.id, model);
        if (kind === "ds1307" || kind === "pcf8574t") this.bus.set(part.id, model);
        if (target === "esp32s3" && (timedKinds.has(kind) || this.bus.has(part.id))) {
          const warning = this.bus.has(part.id) ? "The S3 binding has no external I²C hook."
            : "S3 GPIO batch sampling cannot reliably decode this timing-sensitive device.";
          return { update: (timeUs, pins) => {
            const result = model.update(timeUs, pins);
            result.warnings.push(warning);
            return result;
          } };
        }
        return model;
      };
    }
    return result;
  }

  /** @brief Change keypad contacts without restarting firmware or other devices. */
  setKeys(id, keys) {
    const model = this.live.get(id);
    if (!(model instanceof MatrixKeypad)) return false;
    model.keys = normalizeKeys(keys);
    return true;
  }

  /** @brief Trigger a pickup's transient response without changing its saved settings. */
  knock(id, timeUs) {
    const model = this.live.get(id);
    if (!(model instanceof PiezoPickup)) return false;
    model.knock(timeUs);
    return true;
  }

  /** @brief Route hardware SPI bytes over explicit controller-to-module nets. */
  spiExchange(circuit, target, byte) {
    if (this.spiRoutes === null) {
      const controller = this.project.components.find(part => part.kind === target);
      const [mosiPin, misoPin, clockPin] = target === "mega2560" ? ["D51", "D50", "D52"] : ["D11", "D12", "D13"];
      const route = pin => connectedEndpoints(this.project.wires, key(controller.id, pin));
      const mosi = route(mosiPin), miso = route(misoPin), clock = route(clockPin);
      this.spiRoutes = this.project.components.filter(part =>
        (part.kind === "microsd-module" && clock.has(key(part.id, "SCK")) &&
          mosi.has(key(part.id, "MOSI")) && miso.has(key(part.id, "MISO"))) ||
        (part.kind === "p10-panel" && clock.has(key(part.id, "CLK")) && mosi.has(key(part.id, "DATA"))));
    }
    const cards = [];
    for (const part of this.spiRoutes) {
      const model = this.live.get(part.id);
      if (part.kind === "p10-panel") {
        if (circuit.pinVoltage(part.id, "GND") === 0 && circuit.pinVoltage(part.id, "VCC") >= 4.5 &&
            circuit.pinVoltage(part.id, "VCC") <= 5.5) model.shiftByte(byte);
      } else if (model.selected) {
        cards.push(model);
      }
    }
    return cards.length === 1 ? cards[0].exchange(byte) : 255;
  }

  /** @brief Dispatch a real TWI request through the connected and powered device graph. */
  exchange(circuit, target, address, direction, data) {
    if (this.bus.size === 0) return direction === "write" ? circuit.i2cWrite(address, data) : circuit.i2cRead(address, data);
    const controller = this.project.components.find(part => part.kind === target);
    const [sdaPin, sclPin] = target === "mega2560" ? ["D20", "D21"] : ["A4", "A5"];
    const wires = [...this.project.wires, ...circuit.contactWires()];
    const sda = connectedEndpoints(wires, key(controller.id, sdaPin));
    const scl = connectedEndpoints(wires, key(controller.id, sclPin));
    const attached = id => sda.has(key(id, "SDA")) && scl.has(key(id, "SCL"));
    const matches = [];
    for (const [id, model] of this.bus)
      if (model.address === address && attached(id)) matches.push(model);
    const incumbent = this.project.components.filter(part =>
      part.kind === "ds3231" && Number(part.properties.address ?? 104) === address && attached(part.id) &&
      circuit.pinVoltage(part.id, "GND") === 0 && circuit.pinVoltage(part.id, "VCC") >= 2.3 &&
      circuit.pinVoltage(part.id, "VCC") <= 5.5);
    if (!matches.length && incumbent.length < 2)
      return direction === "write" ? circuit.i2cWrite(address, data) : circuit.i2cRead(address, data);
    const ack = matches.length === 1 && !incumbent.length;
    let bytes = [];
    if (direction === "write") {
      bytes = [...data];
      if (ack) matches[0].write(bytes);
    } else if (ack) {
      bytes = matches[0].read(data);
    }
    circuit.transactions.push({ timeUs: circuit.timeMicros, address,
      direction: direction === "write" && !bytes.length ? "address" : direction, bytes, ack });
    if (circuit.transactions.length > 100) circuit.transactions.shift();
    return direction === "write" ? ack : bytes;
  }
}
