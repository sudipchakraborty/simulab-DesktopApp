/** @file Piecewise-linear native MOSFET, rectifier, and optional flyback winding models. */
const MOSFET_KIND = "irf520";
const RECTIFIER_KIND = "diode-1n4007";
const MOSFET_THRESHOLD_V = 3;
const MOSFET_REFERENCE_GATE_V = 10;
const MOSFET_REFERENCE_OHMS = 0.27;
const channelId = id => JSON.stringify([id, "channel"]);
const bodyDiodeId = id => JSON.stringify([id, "body"]);
const windingId = id => JSON.stringify([id, "winding"]);

function difference(first, second) {
  return first == null || second == null ? null : first - second;
}

function channelResistance(gateV) {
  if (gateV == null || gateV <= MOSFET_THRESHOLD_V) return null;
  const overdrive = Math.max(gateV - MOSFET_THRESHOLD_V, 0.001);
  return MOSFET_REFERENCE_OHMS * Math.max(1, (MOSFET_REFERENCE_GATE_V - MOSFET_THRESHOLD_V) / overdrive);
}

/** @brief Resolve native power parts using the same nodes as the host DC solver. */
export class PowerSwitching {
  constructor(parts) {
    this.switches = parts.filter(part => part.kind === MOSFET_KIND);
    this.rectifiers = parts.filter(part => part.kind === RECTIFIER_KIND);
    this.motors = this.switches.length || this.rectifiers.length ? parts.filter(part => part.kind === "dc-motor") : [];
    this.windingCurrents = new Map();
    this.timeUs = 0;
    this.intervalUs = 0;
  }

  /** @brief Begin a circuit sample. All DC iterations at this timestamp share the same coil history. */
  begin(timeUs) {
    this.intervalUs = timeUs - this.timeUs;
    this.timeUs = timeUs;
  }

  /** @brief Store inductor current once per positive time step. A GPIO edge itself preserves current. */
  finish(currents) {
    if (this.intervalUs > 0) {
      for (const part of this.motors) {
        const current = currents[windingId(part.id)];
        if (current == null) this.windingCurrents.delete(part.id);
        else this.windingCurrents.set(part.id, current);
      }
    }
    this.intervalUs = 0;
  }

  /**
   * @brief Add winding load and back EMF to a connected native power stage.
   * Use a backward-Euler companion when inductance and a parallel rectifier define a turn-off path.
   * @param net Resolve a component pin to its wire-equivalent node.
   * @param components Latest independent motor mechanics observations.
   * @return Linear branches for the DC solver.
   */
  windingBranches(net, components) {
    const rectifiers = this.rectifiers.map(part => [net(part.id, "A"), net(part.id, "K")]);
    const drains = new Set(this.switches.map(part => net(part.id, "D")));
    return this.motors.flatMap(part => {
      const a = net(part.id, "POS"), b = net(part.id, "NEG");
      const hasFlyback = rectifiers.some(([first, second]) => (first === a && second === b) || (first === b && second === a));
      if (a === b || !hasFlyback && !drains.has(a) && !drains.has(b)) return [];
      const inductance = part.properties.windingInductanceH;
      const reactive = hasFlyback && Number.isFinite(inductance) && inductance > 0 && inductance <= 1;
      const stepSeconds = Math.max(this.intervalUs, 0.001) / 1e6;
      const companionOhms = reactive ? inductance / stepSeconds : 0;
      const backEmf = components[part.id]?.values.backEmfV ?? 0;
      const previous = this.windingCurrents.get(part.id) ?? 0;
      return [{ id: windingId(part.id), a, b, ohms: Number(part.properties.resistance ?? 3) + companionOhms,
        voltageDrop: backEmf - companionOhms * previous }];
    });
  }

  /** @brief Add resistive drain-source paths for gates driven above nominal threshold. */
  channelBranches(net, volts) {
    return this.switches.flatMap(({ id }) => {
      const a = net(id, "D"), b = net(id, "S");
      const gateV = difference(volts[net(id, "G")], volts[b]);
      const ohms = channelResistance(gateV);
      return ohms == null ? [] : [{ id: channelId(id), a, b, ohms }];
    });
  }

  /** @brief Model the forward junctions without leakage, reverse recovery, or avalanche. */
  diodeBranches(net) {
    const junction = (id, a, b, voltageDrop, ohms) => ({ id, a, b, voltageDrop, ohms });
    return [
      ...this.switches.map(({ id }) => junction(bodyDiodeId(id), net(id, "S"), net(id, "D"), 0.72, 0.11)),
      ...this.rectifiers.map(({ id }) => junction(id, net(id, "A"), net(id, "K"), 0.65, 0.45)),
    ];
  }

  /** @brief Project electrical currents and terminal voltages into the standard component inspector. */
  observations(components, pinVoltage, currents) {
    const observe = (id, values, warnings = []) => {
      components[id] = { values, warnings, outputs: {}, contacts: [] };
    };
    for (const { id } of this.switches) {
      const gateSourceV = difference(pinVoltage(id, "G"), pinVoltage(id, "S"));
      const drainSourceV = difference(pinVoltage(id, "D"), pinVoltage(id, "S"));
      const onResistanceOhms = channelResistance(gateSourceV);
      const channelCurrentA = drainSourceV == null || gateSourceV == null ? null : currents[channelId(id)] ?? 0;
      const bodyDiodeCurrentA = currents[bodyDiodeId(id)] ?? null;
      const warnings = gateSourceV != null && Math.abs(gateSourceV) > 20
        ? ["IRF520 gate-source voltage exceeds its maximum rating."] : [];
      observe(id, { conducting: onResistanceOhms != null, gateSourceV, drainSourceV,
        onResistanceOhms, channelCurrentA, bodyDiodeCurrentA }, warnings);
    }
    for (const { id } of this.rectifiers) {
      const anodeToCathodeV = difference(pinVoltage(id, "A"), pinVoltage(id, "K"));
      observe(id, { anodeToCathodeV, forwardCurrentA: currents[id] ?? null });
    }
    for (const part of this.motors) {
      const currentA = currents[windingId(part.id)];
      if (currentA == null || !components[part.id]) continue;
      const voltage = Number(part.properties.ratedVoltage ?? 6);
      const speed = Number(part.properties.ratedRpm ?? 6000);
      Object.assign(components[part.id].values, { currentA, torqueNm: currentA * voltage / (speed * Math.PI / 30) });
    }
  }
}
