/** @file Parameter-initialized genuine MCU/circuit session, independent of process transport and Python UI. */
import {
  Esp32S3Runtime, InstrumentSession,
  InstrumentRequestError, parseProject, simulationTarget, projectSignals,
  controllerPinStates, buttonInputs, capabilities, componentPins,
} from "../resources/engine.mjs";
import { DesktopAvrRuntime } from "./avr-analog.mjs";
import { DesktopDevices } from "./desktop-devices.mjs";
import { attachAvrSpi } from "./avr-spi.mjs";
import { checkedNativeProperties } from "./native-parts.mjs";
import { ScopeSampler } from "./scope-sampler.mjs";

/** @brief A transport-safe failure preserving the engine's explicit error contract. */
export class SessionError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

const MAX_ESP_FLASH_BYTES = 16 * 1024 * 1024;
const BUS_EVENTS_PER_FRAME = 128;

function newBusFrame(target) {
  return { supported: target !== "esp32s3", i2c: [], spi: [], dropped: { i2c: 0, spi: 0 } };
}

/** @brief Decode a bounded merged flash image without a repeated-group regular expression. */
function decodeEspFlash(encoded) {
  const failure = () => new SessionError("INVALID_FIRMWARE", "ESP32-S3 requires bounded base64 merged flash bytes.");
  if (typeof encoded !== "string" || !encoded.length || encoded.length % 4 !== 0 ||
      encoded.length > 4 * Math.ceil(MAX_ESP_FLASH_BYTES / 3)) {
    throw failure();
  }
  const padding = encoded.endsWith("==") ? 2 : encoded.endsWith("=") ? 1 : 0;
  if (encoded.length / 4 * 3 - padding > MAX_ESP_FLASH_BYTES ||
      /[^A-Za-z0-9+/]/.test(encoded.slice(0, encoded.length - padding))) {
    throw failure();
  }
  return Buffer.from(encoded, "base64");
}

/** @brief Own a loaded MCU, its parameterized devices and drained output until the host transports it.
 * @param command Validated protocol load command with explicit session and MCU target.
 * @param espBindings Initialized official WASM binding; required only for the S3 target.
 */
export class RuntimeSession {
  constructor(command, espBindings) {
    if (!["uno", "nano", "mega2560", "esp32s3"].includes(command.target))
      throw new SessionError("UNSUPPORTED_TARGET", "Choose uno, nano, mega2560 or esp32s3; no MCU fallback is available.");
    this.id = command.session;
    this.target = command.target;
    this.project = parseProject(JSON.stringify(command.project));
    try {
      this.desktopDevices = new DesktopDevices(command.project.desktopDevices, this.project);
    } catch (error) {
      throw new SessionError("INVALID_DEVICE", error.message);
    }
    if (this.desktopDevices.generators.size) {
      const fastest = Math.max(...[...this.desktopDevices.generators.values()].map(source => source.frequencyHz));
      const clockRate = this.target === "esp32s3" ? 240e6 : 16e6;
      this.generatorCycles = Math.max(16, Math.floor(clockRate / (fastest * 32)));
    }
    if (simulationTarget(this.project) !== this.target)
      throw new SessionError("TARGET_MISMATCH", "Firmware target must match exactly one supported circuit controller.");
    this.inputs = new Map();
    // With no electrical wires, no external device can affect a CPU read. Keep
    // snapshots/real GPIO events, and avoid solving an empty circuit per PIN read.
    this.immediateDevices = this.project.wires.some(wire =>
      ![wire.from.pinId, wire.to.pinId].some(pin => ["DEBUG", "CONSOLE"].includes(pin)));
    this.serial = "";
    this.transitions = [];
    this.busMonitor = newBusFrame(this.target);
    this.scope = new ScopeSampler();
    this.scopeParts = new Map(this.project.components.map(part => [part.id, part]));
    this.devices = this.desktopDevices.runtime(this.project, this.target);
    this.instruments = new InstrumentSession(this.project);
    this.devices.advance(0, {});
    if (this.target === "esp32s3") {
      this.runtime = new Esp32S3Runtime(espBindings, decodeEspFlash(command.firmwareBase64));
    } else {
      const controller = this.project.components.find(part => part.kind === this.target);
      this.runtime = new DesktopAvrRuntime(command.hex, {
        mcu: this.target === "mega2560" ? "atmega2560" : "atmega328p",
        analogInput: (timeUs, gpio) => {
          this.advanceDevices(timeUs, gpio);
          return pinId => this.devices.pinVoltage(controller.id, pinId);
        },
        onCpuReady: cpu => this.attachSpi(cpu),
        i2c: {
          write: (address, bytes) => this.observeI2c(address, "write", bytes),
          read: (address, count) => this.observeI2c(address, "read", count),
        },
        ...(this.immediateDevices ? {
          onGpioTransition: (event, gpio) => this.advanceDevices(event.cycle / 16, gpio, [event]),
          onBeforeInputRead: (timeUs, gpio) => this.advanceDevices(timeUs, gpio),
        } : {}),
      });
    }
    this.applyButtons();
    this.ingest(this.runtime.snapshot());
  }

  /** @brief Wire the fresh AVR SPI peripheral to the connected desktop devices. */
  attachSpi(cpu) {
    attachAvrSpi(cpu, this.target, byte => this.desktopDevices.native.spiExchange(this.devices, this.target, byte),
      event => this.recordBusEvent("spi", event));
  }

  /** @brief Observe the actual AVR TWI callback without changing the logical device dispatch. */
  observeI2c(address, direction, data) {
    const response = this.desktopDevices.native.exchange(this.devices, this.target, address, direction, data);
    const write = direction === "write";
    // The engine replays the whole pending write on each callback. Only the last byte is new on the bus.
    const bytes = write ? data.slice(-1) : [response[0] ?? 255];
    this.recordBusEvent("i2c", { timeUs: this.runtime.cpu.cycles / 16, address,
      direction: write && !bytes.length ? "address" : direction, bytes, ack: write ? Boolean(response) : response.length > 0 });
    return response;
  }

  /** @brief Keep the latest events per protocol until the next transport capture. */
  recordBusEvent(protocol, event) {
    const queue = this.busMonitor[protocol];
    if (queue.length === BUS_EVENTS_PER_FRAME) {
      queue.shift();
      this.busMonitor.dropped[protocol]++;
    }
    queue.push(event);
  }

  /** @brief Return actual architecture-specific support, including unsupported external S3 buses. */
  getCapabilities() {
    return this.target === "esp32s3" ? this.runtime.getCapabilities() : {
      ...capabilities, mcu: this.target === "mega2560" ? "atmega2560" : "atmega328p",
      board: this.target, budgetUnit: "cycles", adc: true, i2c: true, i2cMode: "injected-logical-device-bus",
      spi: true, spiMode: "native-device-master-mode0",
      timers: this.target === "mega2560" ? [0, 1, 2, 3, 4, 5] : [0, 1, 2],
      unverifiedTimers: this.target === "mega2560" ? [2, 3, 4, 5] : [],
      uartInstances: [0], instructionStep: true, sourceDebug: false, physicalHardwareValidated: false,
    };
  }

  /** @brief Settle real behavioral devices before the MCU observes its next PIN/TWI register. */
  advanceDevices(timeUs, gpio, transitions = []) {
    if (!this.immediateDevices) return;
    if (timeUs < this.devices.timeMicros)
      this.devices = this.desktopDevices.runtime(this.project, this.target);
    this.devices.advance(timeUs, gpio, transitions);
    if (transitions.length)
      this.scope.sample(timeUs, (id, pin) => this.devices.pinVoltage(id, pin));
    this.applyDeviceInputs(gpio);
  }

  /** @brief Apply the circuit's resolved inputs, followed by explicitly injected host inputs. */
  applyDeviceInputs(gpio) {
    if (!this.runtime) return;
    for (const [pin, level] of Object.entries(this.devices.inputLevels())) {
      if (gpio[pin] !== null || this.inputs.has(pin)) continue;
      if (this.target !== "esp32s3") this.runtime.setPinLevel(pin, level);
      else if (level !== null) this.runtime.setPin(pin, level === 1);
    }
    for (const [pin, level] of this.inputs) this.writePin(pin, level);
  }

  applyButtons() {
    for (const [pin, high] of Object.entries(buttonInputs(this.project))) this.runtime.setPin(pin, high);
    for (const [pin, level] of this.inputs) this.writePin(pin, level);
  }

  /** @brief Resolve a bounded public digital level without coercing malformed values. */
  setPin(pin, level) {
    if (typeof pin !== "string" || ![null, false, true, 0, 1].includes(level))
      throw new SessionError("INVALID_INPUT", "Pin input needs an explicit pin and boolean, 0, 1 or null level.");
    const value = level === null ? null : level === true || level === 1 ? 1 : 0;
    this.writePin(pin, value);
    this.inputs.set(pin, value);
  }

  writePin(pin, level) {
    if (this.target === "esp32s3") {
      if (level === null) throw new SessionError("UNSUPPORTED_INPUT", "The S3 binding cannot release an external input to floating state.");
      this.runtime.setPin(pin, level === 1);
    } else this.runtime.setPinLevel(pin, level);
  }

  /** @brief Resolve scope probes against present MCU outputs or documented physical terminals. */
  setScopeProbes(revision, probes) {
    const accepted = this.scope.configure(revision, probes, probe => {
      if (typeof probe?.pinId !== "string") return undefined;
      if (probe.mode === "gpio")
        return Object.hasOwn(this.latest.gpio, probe.pinId) ? { pinId: probe.pinId } : undefined;
      if (probe.mode !== "terminal" || typeof probe.componentId !== "string") return undefined;
      const part = this.scopeParts.get(probe.componentId);
      const pin = part && componentPins(part.kind).find(entry => entry.id === probe.pinId);
      if (pin && !pin.electricalType.startsWith("virtual-"))
        return { componentId: probe.componentId, pinId: probe.pinId };
      return undefined;
    });
    if (!accepted) throw new SessionError("INVALID_SCOPE_PROBE", "Select up to two modeled electrical terminals or MCU GPIO outputs.");
  }

  /** @brief Update validated device parameters; switch changes preserve existing model clock/state.
   * @details Other parameter changes recreate the circuit device host at current MCU time. CPU/firmware state is retained.
   */
  setDevice(componentId, properties) {
    if (!properties || typeof properties !== "object" || Array.isArray(properties))
      throw new SessionError("INVALID_DEVICE", "Device properties must be an object.");
    try {
      if (this.desktopDevices.setSwitch(componentId, properties, this.devices) ||
          this.desktopDevices.setPhotoresistor(componentId, properties, this.devices)) {
        this.applyButtons();
        return;
      }
    } catch (error) {
      throw new SessionError("INVALID_DEVICE", error.message);
    }
    const part = this.project.components.find(component => component.id === componentId);
    if (!part || ["uno", "nano", "mega2560", "yd-esp32-s3", "serial-monitor", "debugger"].includes(part.kind))
      throw new SessionError("INVALID_DEVICE", "Choose a circuit device; controller changes require a new load session.");
    if (Object.hasOwn(properties, "knock")) {
      if (Object.keys(properties).length !== 1 || properties.knock !== true ||
          !this.desktopDevices.native.knock(componentId, this.devices.timeMicros))
        throw new SessionError("INVALID_DEVICE", "A knock event needs a piezo pickup and an explicit tap.");
      return;
    }
    if (part.kind === "keypad-4x4" && Object.keys(properties).length === 1 && Object.hasOwn(properties, "keys")) {
      try {
        this.desktopDevices.native.setKeys(componentId, properties.keys);
        part.properties.keys = properties.keys;
      } catch (error) {
        throw new SessionError("INVALID_DEVICE", error.message);
      }
      return;
    }
    const candidate = structuredClone(this.project);
    candidate.components.find(component => component.id === componentId).properties = { ...part.properties, ...properties };
    const validated = parseProject(JSON.stringify(candidate));
    const updated = validated.components.find(component => component.id === componentId);
    let parameters;
    try {
      parameters = checkedNativeProperties(updated);
    } catch (error) {
      throw new SessionError("INVALID_DEVICE", error.message);
    }
    part.properties = updated.properties;
    if (part.kind === "speaker") {
      const load = this.project.components.find(component => component.kind === "resistor" &&
        component.properties.nativeLoadOwner === part.id);
      if (load) load.properties.resistanceOhms = parameters.impedanceOhms;
    }
    if (part.kind === "potentiometer") {
      const fraction = parameters.wiperPercent / 100;
      for (const load of this.project.components.filter(item => item.properties.nativeWiperOwner === part.id)) {
        const section = load.properties.nativeWiperEnd === 1 ? fraction : 1 - fraction;
        load.properties.resistanceOhms = Math.max(1e-6, parameters.resistanceOhms * section);
      }
    }
    if (["switch", "tactile-switch"].includes(part.kind) && Object.keys(properties).every(key => key === "pressed"))
      this.devices.setButton(componentId, part.properties.pressed === true);
    else this.devices = this.desktopDevices.runtime(this.project, this.target);
    this.applyButtons();
  }

  /** @brief Record every drained serial byte and GPIO event until a transport frame consumes them. */
  ingest(snapshot) {
    this.latest = snapshot;
    this.serial += snapshot.serial;
    this.transitions.push(...snapshot.transitions);
    if (this.serial.length > 1_048_576 || this.transitions.length > 65536)
      throw new SessionError("OUTPUT_LIMIT", "Pending desktop output exceeded its bounded buffer; shorten deterministic runs or drain snapshots.");
    if (snapshot.timeMicros < this.devices.timeMicros)
      this.devices = this.desktopDevices.runtime(this.project, this.target);
    const devices = this.devices.advance(snapshot.timeMicros, snapshot.gpio,
      this.target === "esp32s3" ? [] : snapshot.transitions);
    this.scope.sample(snapshot.timeMicros, (id, pin) => this.devices.pinVoltage(id, pin));
    const components = this.desktopDevices.observations(devices, this.devices);
    const contactWires = this.devices.contactWires();
    const projection = projectSignals({ ...this.project, wires: [...this.project.wires, ...contactWires] }, snapshot.gpio);
    projection.components = components;
    projection.pinStates = controllerPinStates(this.project, (id, pin) => this.devices.pinVoltage(id, pin));
    const debug = this.runtime.debugSnapshot?.();
    if (debug) projection.debug = debug;
    projection.instruments = this.instruments.capture(snapshot, debug, contactWires);
    projection.i2c = [...this.devices.transactions];
    Object.assign(projection.ledStates, this.devices.ledStates());
    projection.issues.push(...Object.values(components).flatMap(component => component.warnings));
    this.projection = projection;
    this.applyDeviceInputs(snapshot.gpio);
  }

  /** @brief Execute a single architecture-bounded CPU slice and retain actual device observations. */
  runSlice(budget) {
    const snapshot = this.target === "esp32s3" ? this.runtime.runBatch(budget) : this.runtime.runCycles(budget);
    this.ingest(snapshot);
    return snapshot;
  }

  /** @brief Capture once, drain once; callers can distribute the returned immutable JSON payload. */
  capture() {
    this.ingest(this.runtime.snapshot());
    const snapshot = { ...this.latest, serial: this.serial, transitions: this.transitions };
    this.serial = "";
    this.transitions = [];
    const busMonitor = this.busMonitor;
    this.busMonitor = newBusFrame(this.target);
    return { snapshot, projection: { ...this.projection, busMonitor }, target: this.target, capabilities: this.getCapabilities(),
      oscilloscope: this.scope.drain() };
  }

  /** @brief Lifecycle methods operate on the real runtime and refresh device/instrument state on reset. */
  lifecycle(operation) {
    this.runtime[operation]();
    if (operation === "reset" || operation === "start" && this.latest?.state === "stopped") {
      this.serial = "";
      this.transitions = [];
      this.busMonitor = newBusFrame(this.target);
      this.devices = this.desktopDevices.runtime(this.project, this.target);
      this.instruments.clear();
      this.applyButtons();
    }
  }

  /** @brief Queue bounded UTF-8 bytes into the genuine MCU USART/guest UART. */
  uart(text) {
    if (typeof text !== "string" || Buffer.byteLength(text, "utf8") > 4096)
      throw new SessionError("INPUT_LIMIT", "UART text must encode to at most 4096 bytes.");
    this.runtime.uartInput(new TextEncoder().encode(text));
  }

  /** @brief Step one real AVR instruction; reject unsupported S3 stepping explicitly. */
  step() {
    if (!this.runtime.stepInstruction)
      throw new SessionError("UNSUPPORTED_DEBUG", "Instruction stepping is unavailable for the ESP32-S3 adapter.");
    this.ingest(this.runtime.stepInstruction());
  }

  /** @brief Retain browser instrument wiring checks and recoverable request errors. */
  instrument(componentId, action, text) {
    try {
      const stepped = this.instruments.perform(componentId, action, text, this.runtime, this.devices.contactWires());
      if (action === "reset") {
        this.serial = ""; this.transitions = [];
        this.devices = this.desktopDevices.runtime(this.project, this.target);
        this.applyButtons();
      }
      if (stepped) this.ingest(stepped);
    } catch (error) {
      if (error instanceof InstrumentRequestError) {
        this.instruments.recordError(componentId, error);
        throw error;
      }
      throw error;
    }
  }

  dispose() {
    try { this.runtime.stop(); } finally { this.runtime.dispose?.(); }
    this.inputs.clear(); this.serial = ""; this.transitions = [];
  }
}

export { InstrumentRequestError };
