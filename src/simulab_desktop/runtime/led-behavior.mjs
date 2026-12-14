/** @file Desktop electrical solver extensions for LEDs, photoresistors and named rails. */

import { catalog, CircuitRuntime } from "../resources/engine.mjs";
import { readFileSync } from "node:fs";
import { PHOTORESISTOR_KIND, photoresistorBranch } from "./photoresistor.mjs";
import { PowerSwitching } from "./power-switching.mjs";

const parameters = JSON.parse(readFileSync(new URL("../resources/led-behavior.json", import.meta.url), "utf8"));
const VOLTAGE_TOLERANCE = 1e-9;
const CURRENT_TOLERANCE = 1e-12;
const MAX_DIODE_PASSES = 16;
export const RGB_LED_KIND = "rgb-led-common-cathode";
const CHANNEL_FORWARD_FIELDS = { R: "redForwardVoltageV", G: "greenForwardVoltageV", B: "blueForwardVoltageV" };
const BUILTIN_JUNCTIONS = { led: { A: ["A", "K"] }, [RGB_LED_KIND]: { R: ["R", "K"], G: ["G", "K"], B: ["B", "K"] } };

/** @brief Find the electrical terminals of each die in the loaded catalog.
 * @param kind Runtime component kind.
 * @return Channel-to-[anode, cathode] pairs, or undefined for non-LED devices.
 */
function ledJunctions(kind) {
  return catalog[kind]?.ledJunctions ?? BUILTIN_JUNCTIONS[kind];
}

/** @brief Resolve and validate electrical properties for one LED die.
 * @param part A projected single- or multiple-die LED.
 * @param channel Electrical die channel, independent of the terminal IDs.
 * @return Defaulted model parameters in volts, ohms, and milliamps.
 */
export function ledParameters(part, channel = "A") {
  const defaults = catalog[part.kind]?.defaultProperties ?? {};
  return Object.fromEntries(Object.entries(parameters).map(([key, [fallback, min, max]]) => {
    const field = key === "forwardVoltageV" ? CHANNEL_FORWARD_FIELDS[channel] ?? key : key;
    const value = Object.hasOwn(part.properties, field) ? part.properties[field] : defaults[field] ?? fallback;
    if (!Number.isFinite(value) || value < min || value > max)
      throw new Error(`${field} must be between ${min} and ${max}.`);
    return [key, value];
  }));
}

/** @brief Validate every configured die before committing a device parameter edit.
 * @param part Projected circuit device with proposed properties.
 */
export function validateLedParameters(part) {
  for (const channel of Object.keys(ledJunctions(part.kind) ?? {})) ledParameters(part, channel);
}

// JSON brackets distinguish each internal current ID from a valid physical component ID.
const currentKey = (part, channel) => part.kind === "led" ? part.id : JSON.stringify([part.id, channel]);

/** @brief Resolve LED current as max(0, (VA - VK - VF) / R) using the genuine DC network solver. */
export class DesktopCircuitRuntime extends CircuitRuntime {
  /** @brief Extend the circuit solver with an optional set of nominal rail drivers.
   * @param project Projected native circuit.
   * @param target Runtime target subscribed to the network.
   * @param factories Native device factories for this circuit.
   * @param namedRails Nominal voltages by junction component ID for otherwise undriven nets.
   */
  constructor(project, target, factories, namedRails) {
    super(project, target, factories);
    this.namedRails = namedRails;
    if (namedRails?.size) this.resolve();
  }

  /** @brief Advance reactive branch history once for each actual electrical sample. */
  evaluate(timeUs) {
    this.powerSwitching.begin(timeUs);
    super.evaluate(timeUs);
    this.powerSwitching.finish(this.dcCurrents);
  }

  solveNetwork(nodes, drivers, branches) {
    if (this.namedRails?.size) {
      const driven = { ...drivers };
      for (const [identity, voltage] of this.namedRails) {
        const net = this.netOf.get(this.key(identity, "J"));
        if (net !== undefined && !Object.hasOwn(drivers, net)) (driven[net] ??= []).push(voltage);
      }
      drivers = driven;
    }
    // The base constructor resolves once before the desktop constructor returns.
    this.photoresistors ??= this.project.components.filter(part => part.kind === PHOTORESISTOR_KIND);
    for (const part of this.photoresistors) {
      branches.push(photoresistorBranch(part, this.netOf.get(this.key(part.id, "1")),
        this.netOf.get(this.key(part.id, "2"))));
    }
    this.powerSwitching ??= new PowerSwitching(this.project.components);
    const net = (id, pin) => this.netOf.get(this.key(id, pin));
    if (this.powerSwitching.motors.length) branches.push(...this.powerSwitching.windingBranches(net, this.states));
    if (this.powerSwitching.switches.length) {
      const { volts } = super.solveNetwork(nodes, drivers, branches);
      branches.push(...this.powerSwitching.channelBranches(net, volts));
    }
    const diodes = this.project.components.flatMap(part => {
      const junctions = ledJunctions(part.kind);
      if (!junctions) return [];
      const channels = Object.entries(junctions);
      const antiparallel = channels.length === 2 && channels[0][1][0] === channels[1][1][1] &&
        channels[0][1][1] === channels[1][1][0];
      return channels.map(([channel, [anode, cathode]]) => {
        const { forwardVoltageV, forwardResistanceOhms } = ledParameters(part, channel);
        return {
          id: currentKey(part, channel),
          a: this.netOf.get(this.key(part.id, anode)),
          b: this.netOf.get(this.key(part.id, cathode)),
          ohms: forwardResistanceOhms,
          voltageDrop: forwardVoltageV,
          antiparallel,
        };
      });
    });
    if (this.powerSwitching.switches.length || this.powerSwitching.rectifiers.length)
      diodes.push(...this.powerSwitching.diodeBranches(net));
    if (!diodes.length) return super.solveNetwork(nodes, drivers, branches);

    // Seed the direction of opposing dies with a resistive trial. Seeding both
    // real drops can otherwise remove both dies in a series path and float the
    // midpoint before the conducting direction is known. The trial is discarded.
    let conducting = diodes;
    if (diodes.some(diode => diode.antiparallel)) {
      const { volts } = super.solveNetwork(nodes, drivers,
        [...branches, ...diodes.map(diode => ({ ...diode, voltageDrop: 0 }))]);
      conducting = diodes.filter(({ antiparallel, a, b }) => !antiparallel ||
        volts[a] == null || volts[b] == null || volts[a] - volts[b] >= -VOLTAGE_TOLERANCE);
    }
    for (let pass = 0; pass < MAX_DIODE_PASSES; pass += 1) {
      const dc = super.solveNetwork(nodes, drivers, [...branches, ...conducting]);
      const next = diodes.filter(({ a, b, voltageDrop }) =>
        dc.volts[a] != null && dc.volts[b] != null && dc.volts[a] - dc.volts[b] > voltageDrop + VOLTAGE_TOLERANCE);
      if (next.length === conducting.length && next.every((diode, index) => diode === conducting[index])) {
        for (const { id, a, b } of diodes) {
          if (dc.volts[a] == null || dc.volts[b] == null) dc.currents[id] = null;
          else dc.currents[id] = Math.max(0, dc.currents[id] ?? 0);
        }
        return dc;
      }
      conducting = next;
    }
    const unresolved = super.solveNetwork(nodes, drivers, branches);
    for (const { id } of diodes) unresolved.currents[id] = null;
    unresolved.issues.push("Diode network did not settle within the DC solver limit.");
    return unresolved;
  }

  /** @brief Read the visual state and measurable operating point for one LED die.
   * @param part LED component from the projected circuit.
   * @param channel Electrical die channel, independent of the terminal IDs.
   * @return Instantaneous current, voltage and light state. Unknown values are null.
   */
  ledObservation(part, channel = "A") {
    const [anode, cathode] = ledJunctions(part.kind)[channel];
    const a = this.pinVoltage(part.id, anode), k = this.pinVoltage(part.id, cathode);
    const current = this.dcCurrents[currentKey(part, channel)];
    const forwardCurrentMa = current == null ? null : current * 1000;
    const threshold = ledParameters(part, channel).minimumVisibleCurrentMa;
    return {
      forwardCurrentMa,
      anodeToCathodeV: a == null || k == null ? null : a - k,
      lit: current == null ? null : current > CURRENT_TOLERANCE && forwardCurrentMa >= threshold,
    };
  }

  /** @brief Expose LED operating points under their component ID.
   * @return Single-die operating values or multiple-die operating values grouped by channel.
   */
  ledObservations() {
    return Object.fromEntries(this.project.components.flatMap(part => {
      const junctions = ledJunctions(part.kind);
      if (!junctions) return [];
      if (part.kind === "led") return [[part.id, this.ledObservation(part)]];
      const channels = Object.fromEntries(Object.keys(junctions).map(channel => [channel, this.ledObservation(part, channel)]));
      return [[part.id, { channels }]];
    }));
  }

  /** @brief Resolve the aggregate visual indication for each LED component.
   * @return Map from component ID to light state. Any visible die lights the component.
   */
  ledStates() {
    return Object.fromEntries(Object.entries(this.ledObservations()).map(([id, values]) => {
      if (!values.channels) return [id, values.lit];
      const channels = Object.values(values.channels).map(channel => channel.lit);
      return [id, channels.includes(true) ? true : channels.includes(false) ? false : null];
    }));
  }
}
