/** @file Runtime bindings for compound native parts projected onto portable circuit members. */
import { DesktopCircuitRuntime } from "./led-behavior.mjs";
import { NativeParts } from "./native-parts.mjs";
import { ILLUMINANCE_PROPERTY, PHOTORESISTOR_KIND, photoresistorIlluminance, photoresistorObservation } from "./photoresistor.mjs";
import { checkedGenerator, voltageAt } from "./signal-generator.mjs";

/** @brief Bind stable native IDs to engine members and keep multi-contact edits atomic.
 * @param metadata Optional native-only metadata from the registry's runtime projection.
 * @param project Parsed portable circuit with the projected physical devices.
 */
export class DesktopDevices {
  constructor(metadata = [], project) {
    this.records = new Map();
    this.members = new Set();
    this.supplies = new Map();
    this.namedRails = new Map();
    this.generators = new Map();
    if (!Array.isArray(metadata) || metadata.length > project.components.length)
      throw new Error("Expected bounded desktop device metadata.");
    const parts = new Map(project.components.map(part => [part.id, part]));
    const claim = (id, kind) => {
      if (parts.get(id)?.kind !== kind || this.members.has(id))
        throw new Error("Desktop devices must refer to distinct matching circuit members.");
      this.members.add(id);
      return parts.get(id);
    };
    for (const row of metadata) {
      if (!row || typeof row !== "object" || !parts.has(row.id))
        throw new Error("Missing desktop device circuit identity.");
      if (row.kind === "changeover-switch") {
        if (!Array.isArray(row.paths) || row.paths.length < 1 || row.paths.length > 2 ||
            row.paths[0]?.make !== row.id)
          throw new Error("Expected one or two ganged changeover paths.");
        for (const path of row.paths) {
          const make = claim(path?.make, "switch");
          const broken = claim(path?.break, "switch");
          if (typeof make.properties.pressed !== "boolean" || broken.properties.pressed !== !make.properties.pressed)
            throw new Error("Changeover paths require complementary contacts.");
        }
      } else if (row.kind === "relay-dpdt") {
        claim(row.id, "electromagnetic-switch");
        claim(row.follower, "electromagnetic-switch");
      } else if (row.kind === "relay-spst-12v") {
        claim(row.id, "electromagnetic-switch");
      } else if (row.kind === "dc-supply") {
        claim(row.id, "junction");
        claim(row.negative, "junction");
        if (!Number.isFinite(row.voltage) || row.voltage < .1 || row.voltage > 24)
          throw new Error("DC supply voltage must be between 0.1 and 24 V.");
        this.supplies.set(row.id, row.voltage);
        this.supplies.set(row.negative, 0);
      } else if (row.kind === "named-power-rail") {
        claim(row.id, "junction");
        if (![0, 3.3, 5, 12].includes(row.voltage)) throw new Error("Unknown nominal voltage for a named power rail.");
        this.namedRails.set(row.id, row.voltage);
      } else if (row.kind === "signal-generator" || row.kind === "pattern-generator") {
        const pattern = row.kind === "pattern-generator";
        const outputs = row.outputs ?? [row.id];
        if (!Array.isArray(outputs) || outputs.length !== (pattern ? 8 : 1) || outputs[0] !== row.id)
          throw new Error("Source output pins do not match the specified generator.");
        claim(row.negative, "junction");
        const parameters = checkedGenerator(row.parameters, pattern);
        outputs.forEach((output, bit) => {
          claim(output, "junction");
          this.generators.set(output, {...parameters, bit});
        });
        this.supplies.set(row.negative, 0);
      } else if (row.kind === "oscilloscope") {
        if (!Array.isArray(row.channels) || row.channels.length !== 2 || row.channels[0] !== row.id)
          throw new Error("A scope needs two distinct circuit channels.");
        for (const id of row.channels) claim(id, "junction");
      } else if (row.kind === "voltage-probe") {
        claim(row.id, "junction");
      } else if (row.kind === "wattmeter") {
        claim(row.id, "ammeter");
        claim(row.voltageProbe, "voltmeter");
      } else {
        throw new Error("Unknown desktop device type.");
      }
      this.records.set(row.id, row);
    }
    this.parts = parts;
    this.native = new NativeParts(project);
    this.photoresistors = project.components.filter(part => part.kind === PHOTORESISTOR_KIND);
    this.capacitors = project.components.filter(part => part.kind === "capacitor");
    this.simpleSwitches = project.components.filter(part =>
      ["switch", "tactile-switch"].includes(part.kind) && !this.members.has(part.id));
  }

  /** @brief Initialize the genuine circuit engine, injecting ideal DC rails by its factory interface. */
  runtime(project, target) {
    const factories = this.native.factories(target);
    if (this.supplies.size) {
      factories.junction = part => {
        const voltage = this.supplies.get(part.id);
        const generator = this.generators.get(part.id);
        return { update: time => ({ values: {}, warnings: [], contacts: [],
          outputs: generator ? { J: voltageAt(time, generator, generator.bit) } : voltage === undefined ? {} : { J: voltage } }) };
      };
    }
    return new DesktopCircuitRuntime(project, target, factories, this.namedRails);
  }

  /** @brief Apply both throws of every switch pole before resolving the circuit again. */
  setSwitch(id, properties, circuit) {
    if (!this.members.has(id)) return false;
    const row = this.records.get(id);
    if (row?.kind !== "changeover-switch" || Object.keys(properties).length !== 1 ||
        typeof properties.pressed !== "boolean")
      throw new Error("Only the pressed state of a desktop switch can change live. Reload for other edits.");
    for (const path of row.paths) {
      for (const [member, pressed] of [[path.make, properties.pressed], [path.break, !properties.pressed]]) {
        this.parts.get(member).properties.pressed = pressed;
        circuit.setButton(member, pressed);
      }
    }
    return true;
  }

  /** @brief Update one photoresistor and resolve its live network without resetting circuit state.
   * @param id Placed part identifier.
   * @param properties Exactly one incident illuminance property in lux.
   * @param circuit Active circuit solver with its own copy of the project.
   * @return Whether the selected device was a photoresistor.
   */
  setPhotoresistor(id, properties, circuit) {
    const part = this.parts.get(id);
    if (part?.kind !== PHOTORESISTOR_KIND) return false;
    if (Object.keys(properties).length !== 1 || !Object.hasOwn(properties, ILLUMINANCE_PROPERTY))
      throw new Error("Only the incident illuminance of a photoresistor can change live.");
    const illuminance = photoresistorIlluminance(properties);
    const solvedPart = circuit.project.components.find(component => component.id === id);
    part.properties[ILLUMINANCE_PROPERTY] = illuminance;
    solvedPart.properties[ILLUMINANCE_PROPERTY] = illuminance;
    circuit.resolve();
    return true;
  }

  /** @brief Restore original IDs and contact names in native UI observations. */
  observations(components, circuit) {
    for (const [id, values] of Object.entries(circuit.ledObservations()))
      components[id] = { contacts: [], outputs: {}, warnings: [], values };
    circuit.powerSwitching.observations(components, (id, pin) => circuit.pinVoltage(id, pin), circuit.dcCurrents);
    for (const part of this.photoresistors)
      components[part.id] = { contacts: [], outputs: {}, warnings: [], values: photoresistorObservation(part, circuit) };
    // An ideal capacitor has no conductive branch in the steady-state solver.
    for (const part of this.capacitors) {
      const first = circuit.pinVoltage(part.id, "1"), second = circuit.pinVoltage(part.id, "2");
      components[part.id] = { contacts: [], outputs: {}, warnings: [], values: {
        voltageV: first == null || second == null ? null : first - second,
        currentA: 0, model: "DC steady-state open circuit",
      } };
    }
    for (const part of this.simpleSwitches) {
      const existing = components[part.id];
      components[part.id] = {
        contacts: [], outputs: {}, warnings: [], ...existing,
        values: { ...existing?.values, pressed: part.properties.pressed === true },
      };
    }
    for (const row of this.records.values()) {
      const leader = components[row.id];
      if (row.kind === "relay-dpdt") {
        const follower = components[row.follower];
        components[row.id] = {
          ...leader,
          contacts: [...leader.contacts.map(pins => pins.map(pin => `${pin}1`)),
            ...follower.contacts.map(pins => pins.map(pin => `${pin}2`))],
          warnings: [...new Set([...leader.warnings, ...follower.warnings])],
          values: {
            energized: leader.values.energized && follower.values.energized,
            coilCurrentA: leader.values.coilCurrentA + follower.values.coilCurrentA,
          },
        };
        delete components[row.follower];
      } else if (row.kind === "relay-spst-12v") {
        leader.contacts = leader.contacts.filter(pins => !pins.includes("NC"));
      } else if (row.kind === "dc-supply") {
        components[row.id] = { values: { voltageV: row.voltage }, warnings: [], contacts: [], outputs: {} };
        delete components[row.negative];
      } else if (row.kind === "signal-generator" || row.kind === "pattern-generator") {
        const voltages = row.kind === "pattern-generator"
          ? Object.fromEntries(row.outputs.map((output, bit) => [`D${bit}V`, circuit.pinVoltage(output, "J")]))
          : { voltageV: circuit.pinVoltage(row.id, "J") };
        components[row.id] = { values: { ...row.parameters, ...voltages },
          warnings: [], contacts: [], outputs: {} };
        delete components[row.negative];
        for (const output of row.outputs?.slice(1) ?? []) delete components[output];
      } else if (row.kind === "oscilloscope") {
        components[row.id] = { values: { ch1V: circuit.pinVoltage(row.channels[0], "J"),
          ch2V: circuit.pinVoltage(row.channels[1], "J") }, warnings: [], contacts: [], outputs: {} };
        delete components[row.channels[1]];
      } else if (row.kind === "voltage-probe") {
        components[row.id] = { values: { voltageV: circuit.pinVoltage(row.id, "J") },
          warnings: [], contacts: [], outputs: {} };
      } else if (row.kind === "wattmeter") {
        const probe = components[row.voltageProbe];
        const { currentA } = leader.values;
        const { voltageV } = probe.values;
        const valid = Number.isFinite(currentA) && Number.isFinite(voltageV);
        const overrange = leader.values.status === "overrange" || probe.values.status === "overrange";
        components[row.id] = {
          values: { powerW: valid ? voltageV * currentA : null, voltageV, currentA,
            status: !valid ? "floating-or-conflicting" : overrange ? "overrange" : "ok" },
          warnings: [...new Set([...leader.warnings, ...probe.warnings])], contacts: [], outputs: {},
        };
        delete components[row.voltageProbe];
      } else if (row.kind === "changeover-switch") {
        const pressed = this.parts.get(row.id).properties.pressed;
        const contacts = row.paths.map((_, index) => {
          const suffix = row.paths.length === 1 ? "" : String(index + 1);
          return [`COM${suffix}`, (pressed ? "NO" : "NC") + suffix];
        });
        components[row.id] = { values: { pressed }, warnings: [], contacts, outputs: {} };
      }
    }
    return components;
  }
}
