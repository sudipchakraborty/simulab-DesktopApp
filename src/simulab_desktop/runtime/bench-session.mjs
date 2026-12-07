/** @file Boardless timed simulation using the same solver and instrument transport as MCU runs. */
import { parseProject, componentPins } from "../resources/engine.mjs";
import { SessionError } from "./session.mjs";
import { DesktopDevices } from "./desktop-devices.mjs";
import { ScopeSampler } from "./scope-sampler.mjs";

export class BenchSession {
  /** @brief Initialize a validated circuit and optionally a generator-driven timebase. */
  constructor(command) {
    this.id = command.session;
    this.target = "bench";
    this.project = parseProject(JSON.stringify(command.project));
    this.devices = new DesktopDevices(command.project.desktopDevices, this.project);
    this.scope = new ScopeSampler();
    this.parts = new Map(this.project.components.map(part => [part.id, part]));
    const maxFrequency = Math.max(100, ...[...this.devices.generators.values()].map(source => source.frequencyHz));
    this.sampleSpacing = 1e6 / (maxFrequency * 64);
    this.runtime = { snapshot: () => this.latest, stop: () => this.lifecycle("stop") };
    this.lifecycle("reset");
  }

  lifecycle(operation) {
    if (operation === "reset" || operation === "start" && this.latest.state === "stopped") {
      this.circuit = this.devices.runtime(this.project, "dc");
      this.latest = { state: "ready", cycles: 0, timeMicros: 0, gpio: {}, serial: "", transitions: [] };
      this.states = this.circuit.advance(0, {});
    }
    this.latest.state = { start: "running", resume: "running", pause: "paused", stop: "stopped", reset: "ready" }[operation];
  }

  ingest() {}

  /** @brief Advance and measure a bounded batch using one solver step per sample. */
  runSlice(count) {
    for (let i = 0; i < count && this.latest.state === "running"; i++) {
      this.latest.cycles++;
      this.latest.timeMicros = this.latest.cycles * this.sampleSpacing;
      this.states = this.circuit.advance(this.latest.timeMicros, {});
      this._sample();
    }
    return this.latest;
  }

  setScopeProbes(revision, probes) {
    const accepted = this.scope.configure(revision, probes, probe => {
      const part = this.parts.get(probe?.componentId);
      if (probe?.mode === "terminal" && part && componentPins(part.kind).some(pin => pin.id === probe.pinId))
        return {componentId: part.id, pinId: probe.pinId};
      return undefined;
    });
    if (!accepted) throw new SessionError("INVALID_SCOPE_PROBE", "Choose up to two physical bench terminals.");
  }

  /** @brief Update live input devices without resetting time or scope acquisition. */
  setDevice(id, properties) {
    const part = this.parts.get(id);
    if (!properties || Object.keys(properties).length !== 1)
      throw new SessionError("INVALID_DEVICE", "Edit other bench parameters in Properties, then run again.");
    let photoresistorChanged;
    try {
      photoresistorChanged = this.devices.setPhotoresistor(id, properties, this.circuit);
    } catch (error) {
      throw new SessionError("INVALID_DEVICE", error.message);
    }
    if (photoresistorChanged) {
      this.states = this.circuit.advance(this.latest.timeMicros, {});
      return;
    }
    if (part?.kind === "keypad-4x4" && typeof properties.keys === "string") {
      this.devices.native.setKeys(id, properties.keys);
      part.properties.keys = properties.keys;
    } else if (typeof properties.pressed === "boolean") {
      if (!this.devices.setSwitch(id, properties, this.circuit)) {
        if (!["switch", "tactile-switch"].includes(part?.kind))
          throw new SessionError("INVALID_DEVICE", "The selected part is not a bench switch.");
        part.properties.pressed = properties.pressed;
        this.circuit.setButton(id, properties.pressed);
      }
    } else {
      throw new SessionError("INVALID_DEVICE", "Edit other bench parameters in Properties, then run again.");
    }
    this.states = this.circuit.advance(this.latest.timeMicros, {});
  }

  _sample() {
    this.scope.sample(this.latest.timeMicros, (id, pin) => this.circuit.pinVoltage(id, pin));
  }

  capture() {
    this._sample();
    const components = this.devices.observations(structuredClone(this.states), this.circuit);
    return { snapshot: { ...this.latest }, target: this.target,
      projection: { components, ledStates: this.circuit.ledStates(), issues: this.circuit.dcIssues },
      oscilloscope: this.scope.drain() };
  }

  dispose() {}
}
