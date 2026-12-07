/** @file I²S PCM models and two-terminal audio meters. */
import { logic, powered, state } from "./part-electrical.mjs";

/** @brief Receive standard I²S, inferring 16-, 24- or 32-bit slots at LRCLK boundaries. */
export class I2sSink {
  constructor() { this.reset(); }

  reset() {
    this.clock = this.word = null;
    this.data = this.bits = this.samples = 0;
    this.left = this.right = this.level = 0;
  }

  update(_timeUs, pins) {
    const active = powered(pins, "VIN") && logic(pins.SD) !== 0;
    if (!active) {
      this.reset();
      return state({ powered: false });
    }
    const clock = logic(pins.BCLK);
    const word = logic(pins.LRCLK);
    if (this.clock === 0 && clock === 1 && word !== null) {
      const bit = logic(pins.DIN);
      if (this.word !== null) {
        if (bit === null) {
          this.bits = 100;
        } else if (this.bits < 32) {
          this.data = (this.data << 1) | bit;
          this.bits++;
        } else if (this.bits === 32) {
          this.bits++;
        }
      }
      // I²S changes WS one bit before the new word starts. At the first
      // rising clock with a new WS, the data bit still belongs to the old slot.
      if (this.word !== word) {
        if ([16, 24, 32].includes(this.bits)) {
          const signed = this.data << (32 - this.bits) >> (32 - this.bits);
          const sample = signed / 2 ** (this.bits - 1);
          if (this.word === 0) this.left = sample;
          else this.right = sample;
          this.level = (this.left + this.right) / 2;
          this.samples++;
        }
        this.word = word;
        this.data = this.bits = 0;
      }
    }
    this.clock = clock;
    const commonMode = pins.VIN / 2;
    const differential = commonMode * this.level;
    return state({ powered: true, samples: this.samples, left: this.left, right: this.right, level: this.level },
      { SPK_POS: commonMode + differential, SPK_NEG: commonMode - differential });
  }
}

/** @brief Transmit 24-bit signed PCM in 32-bit I²S slots from a simulated sine source. */
export class I2sMicrophone {
  constructor(toneHz, amplitude) {
    this.toneHz = toneHz;
    this.amplitude = amplitude;
    this.clock = this.word = this.output = null;
    this.bit = 31;
    this.sample = 0;
  }

  update(timeUs, pins) {
    if (!powered(pins, "VDD", "GND", 2.7, 3.6)) {
      this.clock = this.word = this.output = null;
      return state({ powered: false });
    }
    const clock = logic(pins.BCLK);
    const word = logic(pins.LRCLK);
    const channel = logic(pins.SEL);
    if (this.clock === 1 && clock === 0 && word !== null && channel !== null) {
      this.output = this.word === channel && this.bit >= 0 ? (this.sample >>> this.bit) & 1 : null;
      this.bit--;
      if (word !== this.word) {
        this.word = word;
        this.bit = 31;
        this.sample = Math.round(Math.sin(2 * Math.PI * this.toneHz * timeUs / 1e6) * this.amplitude * 8388607) << 8;
      }
    }
    this.clock = clock;
    return state({ powered: true, toneHz: this.toneHz, channel }, { DOUT: this.output === null ? null : this.output * pins.VDD });
  }
}

/** @brief Observe load voltage and recent rising crossings through a speaker. */
export class Speaker {
  constructor(ohms) {
    this.ohms = ohms;
    this.last = this.risingUs = null;
    this.frequencyHz = 0;
  }

  update(timeUs, pins) {
    const voltageV = Number.isFinite(pins.POS) && Number.isFinite(pins.NEG) ? pins.POS - pins.NEG : null;
    if (this.last !== null && this.last <= 0 && voltageV > 0) {
      if (this.risingUs !== null && timeUs > this.risingUs) this.frequencyHz = 1e6 / (timeUs - this.risingUs);
      this.risingUs = timeUs;
    }
    if (this.risingUs !== null && timeUs - this.risingUs > 500000) this.frequencyHz = 0;
    this.last = voltageV;
    return state({ voltageV, frequencyHz: this.frequencyHz,
      instantaneousPowerW: voltageV === null ? null : voltageV ** 2 / this.ohms });
  }
}

/** @brief Represent a forward-powered active buzzer with a fixed acoustic frequency. */
export function activeBuzzer(toneHz) {
  return { update(_timeUs, pins) {
    const voltageV = Number.isFinite(pins.POS) && Number.isFinite(pins.NEG) ? pins.POS - pins.NEG : null;
    const active = voltageV >= 2.5 && voltageV <= 6;
    return state({ voltageV, active, frequencyHz: active ? toneHz : 0 });
  } };
}
