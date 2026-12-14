/** @file Shared signal conventions for desktop behavioral models. */

/** @brief Build one circuit-model observation. Missing outputs are high impedance. */
export function state(values = {}, outputs = {}, contacts = [], warnings = []) {
  return { values, outputs, contacts, warnings };
}

/** @brief Return a resolved digital level, or null for a floating or indeterminate signal. */
export function logic(value, threshold = 2) {
  if (!Number.isFinite(value)) return null;
  if (value <= 0.8) return 0;
  return value >= threshold ? 1 : null;
}

/** @brief Check whether a model has a supply in range and a resolved ground. */
export function powered(pins, rail = "VCC", ground = "GND", min = 2.7, max = 5.5) {
  return pins[ground] === 0 && Number.isFinite(pins[rail]) && pins[rail] >= min && pins[rail] <= max;
}

/** @brief Decode input bits in least-significant-first order. */
export function readBits(pins, names, threshold) {
  let result = 0;
  for (const [index, name] of names.entries()) {
    const bit = logic(pins[name], threshold);
    if (bit === null) return null;
    result |= bit << index;
  }
  return result;
}

/** @brief Model the parallel/serial logic of a powered CD4094. */
export class ShiftRegister {
  shift = 0;
  latched = 0;
  delayed = 0;
  clock = null;

  update(_timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 3, 18)) {
      this.shift = this.latched = this.delayed = 0;
      this.clock = null;
      return state({ powered: false });
    }
    const high = pins.VCC * 0.65;
    const clock = logic(pins.CLK, high);
    const data = logic(pins.DATA, high);
    if (this.clock === 0 && clock === 1 && data !== null) this.shift = ((this.shift << 1) | data) & 255;
    if (this.clock === 1 && clock === 0) this.delayed = this.shift >> 7;
    this.clock = clock;
    if (logic(pins.STR, high) === 1) this.latched = this.shift;
    const enabled = logic(pins.OE, high) === 1;
    const outputs = { QS: (this.shift >> 7) * pins.VCC, QS_PRIME: this.delayed * pins.VCC };
    if (enabled) for (let i = 0; i < 8; i++) outputs["Q" + (i + 1)] = ((this.latched >> i) & 1) * pins.VCC;
    return state({ powered: true, shift: this.shift, latched: this.latched, enabled }, outputs);
  }
}

/** @brief Resolve a MAX485's ideal line driver and differential receiver. */
export class Rs485 {
  update(_timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 4.75, 5.25)) return state({ powered: false });
    const transmit = logic(pins.DE) === 1;
    const receive = logic(pins.RE) === 0;
    const tx = logic(pins.DI);
    const outputs = {};
    if (transmit && tx !== null) {
      outputs.A = tx ? 3.5 : 1.5;
      outputs.B = tx ? 1.5 : 3.5;
    }
    const a = outputs.A ?? pins.A;
    const b = outputs.B ?? pins.B;
    const differentialV = Number.isFinite(a) && Number.isFinite(b) ? a - b : null;
    const received = differentialV === null ? (a == null && b == null ? 1 : null)
      : differentialV >= 0.2 ? 1 : differentialV <= -0.2 ? 0 : null;
    if (receive && received !== null) outputs.RO = received * pins.VCC;
    return state({ powered: true, transmit, receive, differentialV, received }, outputs);
  }
}

/** @brief Construct an interactive passive 4×4 switch matrix. */
export class MatrixKeypad {
  constructor(keys = "") { this.keys = keys; }

  update() {
    const contacts = Array.from(this.keys).map(key => {
      const index = "123A456B789C*0#D".indexOf(key);
      return ["R" + (Math.floor(index / 4) + 1), "C" + (index % 4 + 1)];
    });
    return state({ keys: this.keys }, {}, contacts);
  }
}

/** @brief Construct a ground-referenced linear temperature sensor with its supply limits. */
export function temperatureSensor(temperatureC, offsetV = 0, minSupply = 4, maxSupply = 30) {
  return { update(_timeUs, pins) {
    const voltageV = powered(pins, "VCC", "GND", minSupply, maxSupply) ? offsetV + temperatureC * 0.01 : null;
    return state({ temperatureC, voltageV }, { OUT: voltageV });
  } };
}

/** @brief Apply one damped piezo knock pulse on the live circuit at the MCU's emulated time. */
export class PiezoPickup {
  constructor(peakV) {
    this.peakV = peakV;
    this.knockedAt = -Infinity;
  }

  knock(timeUs) {
    this.knockedAt = timeUs;
  }

  update(timeUs, pins) {
    const elapsed = timeUs - this.knockedAt;
    const active = elapsed >= 0 && elapsed < 3000;
    const voltageV = active && pins.NEG === 0 ? this.peakV * (1 - elapsed / 6000) : null;
    return state({ active: voltageV !== null, voltageV }, voltageV === null ? {} : { POS: voltageV }, [],
      active && voltageV === null ? ["Connect the piezo return to ground."] : []);
  }
}

/** @brief Approximate the regulated ADXL335 module at its nominal analog sensitivity. */
export function analogAccelerometer(accelerationXG, accelerationYG, accelerationZG) {
  return { update(_timeUs, pins) {
    const axes = { X: accelerationXG, Y: accelerationYG, Z: accelerationZG };
    const enabled = powered(pins, "VIN", "GND", 3.3, 5.5);
    const outputs = Object.fromEntries(Object.entries(axes).map(([axis, acceleration]) =>
      [axis, enabled ? 1.65 + 0.33 * acceleration : null]));
    return state(axes, outputs);
  } };
}

/** @brief Emit the Parallax module's nominal 100 Hz acceleration-dependent duty cycle. */
export function dutyCycleAccelerometer(accelerationXG, accelerationYG) {
  return { update(timeUs, pins) {
    const phase = timeUs % 10000;
    const enabled = powered(pins, "VCC", "GND", 3.3, 5.5);
    const output = acceleration => enabled ? (phase < 5000 + 1250 * acceleration ? pins.VCC : 0) : null;
    return state({ accelerationXG, accelerationYG }, { X: output(accelerationXG), Y: output(accelerationYG) });
  } };
}

/** @brief Model the Parallax PING))) shared trigger/echo pin at room temperature. */
export function ultrasonicPing(distanceCm) {
  let triggerAt = null;
  let echoAt = -Infinity;
  let echoEnd = -Infinity;
  return { update(timeUs, pins) {
    if (!powered(pins, "VCC", "GND", 4.5, 5.5)) {
      triggerAt = null;
      echoAt = echoEnd = -Infinity;
      return state({ distanceCm, echo: false });
    }
    if (timeUs >= echoEnd + 200) {
      if (logic(pins.SIG) === 1) {
        triggerAt ??= timeUs;
      } else if (triggerAt !== null) {
        if (timeUs - triggerAt >= 2) {
          echoAt = timeUs + 350;
          echoEnd = echoAt + distanceCm * 58;
        }
        triggerAt = null;
      }
    }
    const echo = timeUs >= echoAt && timeUs < echoEnd;
    return state({ distanceCm, echo }, { SIG: timeUs < echoEnd + 200 ? (echo ? pins.VCC : 0) : null });
  } };
}

/** @brief Approximate an NPN or PNP transistor as a saturated contact. */
export function transistor(pnp) {
  return { update(_timeUs, pins) {
    const baseEmitterV = Number.isFinite(pins.B) && Number.isFinite(pins.E) ? pins.B - pins.E : null;
    const conducting = baseEmitterV !== null && (pnp ? baseEmitterV <= -0.65 : baseEmitterV >= 0.65);
    return state({ conducting, baseEmitterV }, {}, conducting ? [["C", "E"]] : []);
  } };
}

/** @brief Drive an isolated, low-current phototransistor contact from the input LED. */
export function optocoupler4n35() {
  let visibleUntil = -Infinity;
  return { update(timeUs, pins) {
    const inputVolts = Number.isFinite(pins.A) && Number.isFinite(pins.K) ? pins.A - pins.K : null;
    const opticallyDriven = inputVolts !== null && inputVolts >= 0.8;
    const baseVolts = Number.isFinite(pins.B) && Number.isFinite(pins.E) ? pins.B - pins.E : null;
    const conducting = opticallyDriven || (baseVolts !== null && baseVolts >= 0.65);
    if (opticallyDriven) visibleUntil = timeUs + 350_000;
    return state({ conducting, inputVolts, channels: { G: { lit: timeUs < visibleUntil } } },
      {}, conducting ? [["C", "E"]] : []);
  } };
}
