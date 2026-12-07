/** @file I²C peripherals evaluated by the AVR logical bus with actual circuit connectivity. */
import { logic, powered, readBits, state } from "./part-electrical.mjs";

const bcd = value => ((Math.floor(value / 10) << 4) | (value % 10));
const decimal = value => (value >> 4) * 10 + (value & 15);

/** @brief DS1307 calendar, register pointer, write protection by supply, and open-drain SQW. */
export class Ds1307 {
  constructor(epoch) {
    this.calendar = Date.parse(epoch);
    this.weekday = new Date(this.calendar).getUTCDay() + 1;
    this.ram = new Uint8Array(64);
    this.pointer = this.timeUs = this.remainder = 0;
    this.halted = false;
    this.hour12 = false;
    this.supplied = false;
    this.address = null;
  }

  update(timeUs, pins) {
    const usable = powered(pins, "VCC", "GND", 4.5, 5.5);
    this.address = usable ? 0x68 : null;
    if (!this.halted && this.supplied) {
      this.remainder += timeUs - this.timeUs;
      const seconds = Math.floor(this.remainder / 1e6);
      const days = Math.floor((this.calendar + seconds * 1000) / 864e5) - Math.floor(this.calendar / 864e5);
      this.calendar += seconds * 1000;
      this.weekday = (this.weekday - 1 + days) % 7 + 1;
      this.remainder -= seconds * 1e6;
    }
    this.timeUs = timeUs;
    this.supplied = usable || (pins.GND === 0 && pins.VBAT >= 2 && pins.VBAT <= 3.5);
    const control = this.ram[7];
    const square = [1, 4096, 8192, 32768][control & 3];
    const low = control & 16 ? !this.halted && Math.floor((this.timeUs / 1e6) * 2 * square) % 2 === 1 : !(control & 128);
    return state({ powered: usable, halted: this.halted, dateTime: new Date(this.calendar).toISOString() },
      { SQW: this.supplied && low ? 0 : null });
  }

  encodeClock() {
    const d = new Date(this.calendar);
    const hour = d.getUTCHours();
    return [
      bcd(d.getUTCSeconds()) | (this.halted ? 128 : 0), bcd(d.getUTCMinutes()),
      this.hour12 ? 64 | (hour >= 12 ? 32 : 0) | bcd(hour % 12 || 12) : bcd(hour),
      this.weekday, bcd(d.getUTCDate()), bcd(d.getUTCMonth() + 1), bcd(d.getUTCFullYear() % 100),
    ];
  }

  write(bytes) {
    if (!bytes.length) return;
    this.pointer = bytes[0] & 63;
    const registers = this.encodeClock();
    let clockEdited = false;
    for (const value of bytes.slice(1)) {
      if (this.pointer < 7) {
        registers[this.pointer] = value;
        if (this.pointer === 0) this.remainder = 0;
        clockEdited = true;
      } else {
        this.ram[this.pointer] = this.pointer === 7 ? value & 0x93 : value;
      }
      this.pointer = (this.pointer + 1) & 63;
    }
    if (!clockEdited) return;
    const [second, minute, hour, weekday, day, month, year] = registers;
    this.halted = !!(second & 128);
    this.hour12 = !!(hour & 64);
    const hours = this.hour12 ? decimal(hour & 31) % 12 + (hour & 32 ? 12 : 0) : decimal(hour & 63);
    const values = [decimal(year), decimal(month & 31), decimal(day & 63), hours, decimal(minute & 127), decimal(second & 127)];
    if (values[1] >= 1 && values[1] <= 12 && values[2] >= 1 && values[2] <= 31 &&
        hours <= 23 && values[4] <= 59 && values[5] <= 59) {
      this.calendar = Date.UTC(2000 + values[0], values[1] - 1, values[2], hours, values[4], values[5]);
      if (weekday >= 1 && weekday <= 7) this.weekday = weekday;
    }
  }

  read(count) {
    const clock = this.encodeClock();
    return Array.from({ length: count }, () => {
      const value = this.pointer < 7 ? clock[this.pointer] : this.ram[this.pointer];
      this.pointer = (this.pointer + 1) & 63;
      return value;
    });
  }
}

const gpioNames = Array.from({ length: 8 }, (_, i) => "P" + i);

/** @brief PCF8574T latched sinks, external input sampling and change interrupt. */
export class Pcf8574 {
  latch = 255;
  observed = 255;
  acknowledged = 255;
  wasPowered = false;
  address = null;

  update(_timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 2.5, 6)) {
      this.address = null;
      this.wasPowered = false;
      this.latch = this.acknowledged = 255;
      return state({ powered: false });
    }
    const threshold = pins.VCC * 0.7;
    const strapped = readBits(pins, ["A0", "A1", "A2"], threshold);
    this.address = strapped === null ? null : 0x20 | strapped;
    const outputs = {};
    this.observed = 0;
    gpioNames.forEach((name, i) => {
      const mask = 1 << i;
      if (!(this.latch & mask)) outputs[name] = 0;
      else if (logic(pins[name], threshold) !== 0) this.observed |= mask;
    });
    if (!this.wasPowered) this.acknowledged = this.observed;
    this.wasPowered = true;
    const interrupt = ((this.observed ^ this.acknowledged) & this.latch) !== 0;
    if (interrupt) outputs.INT = 0;
    return state({ powered: true, address: this.address, latch: this.latch, port: this.observed, interrupt }, outputs);
  }

  write(bytes) {
    if (bytes.length) {
      this.latch = bytes.at(-1);
      this.acknowledged = this.observed & this.latch;
    }
  }

  read(count) {
    this.acknowledged = this.observed;
    return Array(count).fill(this.observed);
  }
}
