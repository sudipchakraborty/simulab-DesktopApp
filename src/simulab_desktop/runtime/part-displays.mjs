/** @file Parallel character, multiplexed segment and LED matrix models. */
import { logic, powered, readBits, state } from "./part-electrical.mjs";

const lcdPins = Array.from({ length: 8 }, (_, index) => "D" + index);

/** @brief Model DDRAM, CGRAM, display control and 4/8-bit HD44780 transfers. */
export class CharacterLcd {
  constructor(rows) { this.rows = rows; this.reset(); }

  reset() {
    this.ddram = new Uint8Array(128).fill(32);
    this.cgram = new Uint8Array(64);
    this.address = 0;
    this.cgramSelected = false;
    this.on = false;
    this.step = 1;
    this.shiftOnEntry = false;
    this.shift = 0;
    this.fourBit = false;
    this.nibble = null;
    this.readLowNibble = false;
    this.enable = null;
    this.busyUntil = 0;
  }

  moveAddress(direction) {
    let address = this.address + direction;
    if (!this.cgramSelected) {
      if (address === 0x28) address = 0x40;
      if (address === 0x68) address = 0;
      if (address === 0x3f) address = 0x27;
      if (address === -1) address = 0x67;
    }
    this.address = address & (this.cgramSelected ? 63 : 127);
  }

  write(value, data, timeUs) {
    if (timeUs < this.busyUntil) return;
    this.busyUntil = timeUs + 37;
    if (data) {
      (this.cgramSelected ? this.cgram : this.ddram)[this.address] = value;
      this.moveAddress(this.step);
      if (this.shiftOnEntry && !this.cgramSelected) this.shift = (this.shift + this.step + 40) % 40;
    } else if (value & 128) {
      this.address = value & 127;
      this.cgramSelected = false;
    } else if (value & 64) {
      this.address = value & 63;
      this.cgramSelected = true;
    } else if (value & 32) {
      this.fourBit = !(value & 16);
    } else if (value & 16) {
      if (value & 8) this.shift = (this.shift + (value & 4 ? 39 : 1)) % 40;
      else this.moveAddress(value & 4 ? 1 : -1);
    } else if (value & 8) {
      this.on = !!(value & 4);
    } else if (value & 4) {
      this.step = value & 2 ? 1 : -1;
      this.shiftOnEntry = !!(value & 1);
    } else if (value) {
      if (value === 1) this.ddram.fill(32);
      this.address = this.shift = 0;
      this.cgramSelected = false;
      this.busyUntil = timeUs + 1520;
    }
  }

  update(timeUs, pins) {
    if (!powered(pins, "VDD", "VSS", 2.7)) {
      if (this.enable !== null || this.on) this.reset();
      return state({ powered: false });
    }
    const enable = logic(pins.E);
    const read = logic(pins.RW);
    const data = logic(pins.RS);
    const outputs = {};
    if (enable === 1 && read === 1 && data !== null) {
      const value = data ? (this.cgramSelected ? this.cgram : this.ddram)[this.address]
        : this.address | (timeUs < this.busyUntil ? 128 : 0);
      const bits = this.fourBit ? this.readLowNibble ? value & 15 : value >> 4 : value;
      const names = this.fourBit ? lcdPins.slice(4) : lcdPins;
      names.forEach((name, index) => { outputs[name] = ((bits >> index) & 1) * pins.VDD; });
    }
    if (this.enable === 1 && enable === 0 && data !== null) {
      if (read === 0) {
        const upper = readBits(pins, lcdPins.slice(4));
        if (upper !== null && this.fourBit) {
          if (this.nibble === null) this.nibble = upper;
          else {
            this.write((this.nibble << 4) | upper, data === 1, timeUs);
            this.nibble = null;
          }
        } else if (upper !== null) {
          const lower = readBits(pins, lcdPins.slice(0, 4));
          // During standard 4-bit initialization the lower data pins are unwired.
          if (lower !== null || (data === 0 && (upper === 2 || upper === 3)))
            this.write((upper << 4) | (lower ?? 0), data === 1, timeUs);
        }
      } else if (read === 1) {
        if (!this.fourBit || this.readLowNibble) {
          if (data === 1) this.moveAddress(this.step);
        }
        this.readLowNibble = this.fourBit && !this.readLowNibble;
      }
    }
    this.enable = enable;
    const values = { powered: true, displayOn: this.on, address: this.address };
    [0, 0x40, 16, 0x50].slice(0, this.rows).forEach((address, index) => {
      const base = address & 0x40;
      values["row" + (index + 1)] = Array.from({ length: 16 }, (_, column) => {
        const byte = this.ddram[base + ((address & 0x3f) + this.shift + column) % 40];
        return !this.on ? " " : byte >= 32 && byte <= 126 ? String.fromCharCode(byte) : "·";
      }).join("");
    });
    return state(values, outputs);
  }
}

/** @brief Read independently driven diode segments without solving nonlinear LED current. */
export function sevenSegment(commonAnode) {
  return { update(_timeUs, pins) {
    const segments = ["A", "B", "C", "D", "E", "F", "G", "DP"].filter(pin =>
      Number.isFinite(pins.COM) && Number.isFinite(pins[pin]) &&
      (commonAnode ? pins.COM - pins[pin] : pins[pin] - pins.COM) >= 1.6);
    return state({ segments: segments.join(",") });
  } };
}

/** @brief Sample a passive row-anode, column-cathode LED matrix with a perceptual hold time.
 *  @param size Square matrix dimension. Terminals are R1…Rn and C1…Cn.
 *  @param holdUs Duration that a scan pulse remains visible, in simulated microseconds.
 *  @details Forward voltage controls the visible state. Drive current and brightness are not modeled.
 */
export class PassiveLedMatrix {
  constructor(size, holdUs = 30_000) {
    this.size = size;
    this.holdUs = holdUs;
    this.rows = Array.from({ length: size }, (_, i) => `R${i + 1}`);
    this.columns = Array.from({ length: size }, (_, i) => `C${i + 1}`);
    this.visibleUntil = new Float64Array(size * size);
    this.visible = new Uint8Array(size * size);
    this.pixels = Array(size).fill("0".repeat(size)).join("/");
    this.lastTime = -Infinity;
  }

  update(timeUs, pins) {
    if (timeUs < this.lastTime) this.visibleUntil.fill(0);
    this.lastTime = timeUs;
    let changed = false;
    for (let row = 0; row < this.size; row++) {
      const anode = pins[this.rows[row]];
      for (let column = 0; column < this.size; column++) {
        const cathode = pins[this.columns[column]];
        const index = row * this.size + column;
        if (Number.isFinite(anode) && Number.isFinite(cathode) && anode - cathode >= 1.6) {
          this.visibleUntil[index] = timeUs + this.holdUs;
        }
        const visible = Number(this.visibleUntil[index] > timeUs);
        if (this.visible[index] === visible) continue;
        this.visible[index] = visible;
        changed = true;
      }
    }
    if (changed) {
      this.pixels = this.rows.map((_, row) =>
        this.visible.subarray(row * this.size, (row + 1) * this.size).join("")).join("/");
    }
    return state({ width: this.size, height: this.size, pixels: this.pixels });
  }
}

/** @brief Decode clock, latch and output-enable for an explicit HUB75E or HUB12 reference scan. */
export class MatrixPanel {
  constructor(rgb) {
    this.rgb = rgb;
    this.width = rgb ? 64 : 32;
    this.height = rgb ? 64 : 16;
    this.frame = Array.from({ length: this.height }, () => new Uint8Array(this.width));
    this.shift = new Uint8Array(rgb ? this.width : this.width * 4);
    this.next = 0;
    this.clock = this.latch = this.lastRow = this.lastEnabled = null;
    this.dirty = true;
    this.pixels = "";
  }

  shiftPixel(data) {
    this.shift[this.next] = data;
    this.next = (this.next + 1) % this.shift.length;
  }

  /** @brief Shift a HUB12 byte from the AVR hardware SPI master. */
  shiftByte(byte) {
    for (let bit = 7; bit >= 0; bit--) this.shiftPixel((byte >> bit) & 1);
  }

  update(_timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 4.5, 5.5)) {
      this.clock = this.latch = this.lastRow = this.lastEnabled = null;
      this.next = 0;
      this.output = null;
      for (const row of this.frame) row.fill(0);
      this.shift.fill(0);
      this.dirty = true;
      return state({ powered: false, width: this.width, height: this.height });
    }
    const clock = logic(pins.CLK);
    const latch = logic(pins.LAT);
    const address = readBits(pins, this.rgb ? ["A", "B", "C", "D", "E"] : ["A", "B"]);
    const enabled = logic(pins.OE) === (this.rgb ? 0 : 1);
    if (this.clock === 0 && clock === 1) {
      const data = readBits(pins, this.rgb ? ["R1", "G1", "B1", "R2", "G2", "B2"] : ["DATA"]);
      if (data !== null) this.shiftPixel(data);
    }
    const latched = this.latch === 0 && latch === 1;
    if (latched) this.output = Uint8Array.from(this.shift, (_, i) => this.shift[(this.next + i) % this.shift.length]);
    if (enabled && address !== null && this.output && (latched || !this.lastEnabled || address !== this.lastRow)) {
      if (this.rgb) {
        for (let column = 0; column < this.width; column++) {
          this.frame[address][column] = this.output[column] & 7;
          this.frame[address + 32][column] = this.output[column] >> 3;
        }
      } else {
        for (let bank = 0; bank < 4; bank++) {
          const row = this.frame[address + bank * 4];
          for (let column = 0; column < this.width; column++) {
            const byte = Math.floor(column / 8);
            const bit = column % 8;
            row[column] = 1 - this.output[(byte * 4 + (3 - bank)) * 8 + bit];
          }
        }
      }
      this.dirty = true;
    }
    this.clock = clock;
    this.latch = latch;
    this.lastEnabled = enabled;
    this.lastRow = address;
    if (this.dirty) {
      this.pixels = this.frame.map(row => row.join("")).join("/");
      this.dirty = false;
    }
    return state({ powered: true, enabled, width: this.width, height: this.height, pixels: this.pixels });
  }
}
