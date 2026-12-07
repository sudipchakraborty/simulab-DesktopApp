/** @file Generic two-terminal light-dependent resistor for the native circuit solver. */

import { readFileSync } from "node:fs";

export const PHOTORESISTOR_KIND = "ldr";
export const ILLUMINANCE_PROPERTY = "illuminanceLux";
const profile = JSON.parse(readFileSync(new URL("../resources/photoresistor-model.json", import.meta.url), "utf8"));

/** @brief Read and validate the explicitly set incident light level.
 * @param properties Adjustable model properties of a photoresistor.
 * @return Illuminance in lux, defaulting to the curve's reference illumination.
 */
export function photoresistorIlluminance(properties) {
  const value = Object.hasOwn(properties, ILLUMINANCE_PROPERTY)
    ? properties[ILLUMINANCE_PROPERTY]
    : profile.referenceIlluminanceLux;
  if (!Number.isFinite(value) || value < 0 || value > profile.maximumIlluminanceLux)
    throw new Error(`Illuminance must be between 0 and ${profile.maximumIlluminanceLux} lux.`);
  return value;
}

/** @brief Convert incident light to resistance using the bounded generic light-response curve.
 * @param illuminanceLux Validated non-negative incident illuminance in lux.
 * @return Resistance in ohms. Falls with increasing illuminance, down to the bright limit.
 */
function resistanceAt(illuminanceLux) {
  if (!illuminanceLux) return profile.darkResistanceOhms;
  const resistance = profile.referenceResistanceOhms *
    (profile.referenceIlluminanceLux / illuminanceLux) ** profile.exponent;
  return Math.min(profile.darkResistanceOhms, Math.max(profile.minimumResistanceOhms, resistance));
}

/** @brief Add a passive, bidirectional resistor between two solved circuit nets.
 * @param part Photoresistor circuit member.
 * @param a Net for physical terminal 1.
 * @param b Net for physical terminal 2.
 * @return Resistor branch accepted by the circuit solver.
 */
export function photoresistorBranch(part, a, b) {
  return { id: part.id, a, b, ohms: resistanceAt(photoresistorIlluminance(part.properties)) };
}

/** @brief Read the effective resistance and solved electrical operating point.
 * @param part Photoresistor circuit member with the current illuminance setting.
 * @param circuit Active circuit solver.
 * @return Model illuminance, resistance and signed pin 1-to-2 voltage and current.
 */
export function photoresistorObservation(part, circuit) {
  const illuminanceLux = photoresistorIlluminance(part.properties);
  const a = circuit.pinVoltage(part.id, "1");
  const b = circuit.pinVoltage(part.id, "2");
  return { illuminanceLux, resistanceOhms: resistanceAt(illuminanceLux),
    voltageV: a == null || b == null ? null : a - b, currentA: circuit.dcCurrents[part.id] ?? null };
}
