/** @file Static boardless DC preview using the existing SimuLab circuit engine. */
import { parseProject } from "../resources/engine.mjs";
import { DesktopDevices } from "./desktop-devices.mjs";
import { nativeKinds } from "./native-parts.mjs";
import { SessionError } from "./session.mjs";

const SUPPORTED_KINDS = new Set([
  "junction", "resistor", "led", "switch", "tactile-switch",
  "relay", "electromagnetic-switch", "voltmeter", "ammeter",
]);
const RELAY_KINDS = new Set(["relay", "electromagnetic-switch"]);
// The imported relay models cap their switching delay at 1,000,000 µs.
const RELAY_SETTLE_INTERVAL_US = 1_000_000;
const RELAY_SETTLE_STEPS = 12;

function settleContacts(circuit, relays, components) {
  const signature = states => JSON.stringify(relays.map(relay => states[relay.id].contacts));
  let previous = signature(components);
  let steadyPasses = 0;
  for (let pass = 1; pass <= RELAY_SETTLE_STEPS; pass += 1) {
    components = circuit.advance(pass * RELAY_SETTLE_INTERVAL_US, {});
    const state = signature(components);
    steadyPasses = state === previous ? steadyPasses + 1 : 0;
    // Allow a downstream relay to observe a contact change on one pass and
    // complete its own delay on the next pass.
    if (steadyPasses === 2) return components;
    previous = state;
  }
  throw new SessionError("DC_UNSETTLED", "Relay contacts did not reach a steady state.");
}

/** @brief Resolve one boardless operating point and expose its component states.
 * @param input Runtime-projected circuit with optional DesktopDevices metadata.
 * @return Component states, LED indications and solver/model diagnostics.
 */
export function solveDcSnapshot(input) {
  const project = parseProject(JSON.stringify(input));
  const unsupported = boardlessKinds(project);
  if (unsupported.length)
    throw new SessionError("DC_UNSUPPORTED_COMPONENT", `DC preview cannot evaluate: ${unsupported.join(", ")}.`);
  let devices;
  try {
    devices = new DesktopDevices(input.desktopDevices, project);
  } catch (error) {
    throw new SessionError("INVALID_DEVICE", error.message);
  }
  const circuit = devices.runtime(project, "dc");
  let states = circuit.advance(0, {});
  if (project.components.some(part => nativeKinds.has(part.kind))) {
    // Allow ideal outputs and contacts to propagate through cascaded DC devices.
    for (let pass = 0; pass < 4; pass++) states = circuit.advance(0, {});
  }
  const relays = project.components.filter(part => RELAY_KINDS.has(part.kind));
  if (relays.length) states = settleContacts(circuit, relays, states);
  const components = devices.observations(states, circuit);
  const issues = [...new Set([...circuit.dcIssues, ...Object.values(components).flatMap(part => part.warnings)])];
  return { ledStates: circuit.ledStates(), components, issues };
}

/** @brief Report component types outside the supported boardless circuit models. */
export function boardlessKinds(project) {
  return [...new Set(project.components.map(part => part.kind)
    .filter(kind => !SUPPORTED_KINDS.has(kind) && !nativeKinds.has(kind)))];
}
