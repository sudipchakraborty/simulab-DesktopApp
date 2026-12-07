/** @file Ideal ground-referenced source, evaluated by the circuit solver at simulated time. */
const LIMITS = { frequencyHz: [1, 100000], amplitudeVpp: [0, 24], offsetV: [-12, 12], dutyPercent: [1, 99] };

/** @brief Validate saved generator settings before creating a time-dependent source. */
export function checkedGenerator(parameters, pattern = false) {
  if (pattern) {
    if (!parameters || typeof parameters.pattern !== "string" ||
        !/^[0-9a-f]{2}(?: [0-9a-f]{2}){0,255}$/i.test(parameters.pattern) ||
        !Number.isFinite(parameters.frequencyHz) || parameters.frequencyHz < 1 || parameters.frequencyHz > 100000 ||
        !Number.isFinite(parameters.logicHighV) || parameters.logicHighV < 0.1 || parameters.logicHighV > 12)
      throw new Error("Invalid pattern bytes, step rate, or logic voltage.");
    return { ...parameters, words: parameters.pattern.split(" ").map(word => Number.parseInt(word, 16)) };
  }
  if (!parameters || !["square", "sine", "triangle", "sawtooth"].includes(parameters.waveform))
    throw new Error("Choose a square, sine, triangle or sawtooth waveform.");
  for (const [key, [min, max]] of Object.entries(LIMITS))
    if (!Number.isFinite(parameters[key]) || parameters[key] < min || parameters[key] > max)
      throw new Error(`${key} must be between ${min} and ${max}.`);
  return parameters;
}

/** @brief Evaluate a source at simulator time in microseconds. */
export function voltageAt(timeUs, {waveform, frequencyHz, amplitudeVpp, offsetV, dutyPercent, words, logicHighV}, bit) {
  const cycles = timeUs * frequencyHz / 1e6;
  if (words) return words[Math.floor(cycles + 1e-10) % words.length] & (1 << bit) ? logicHighV : 0;
  const phase = cycles - Math.floor(cycles);
  let level;
  switch (waveform) {
    case "sine": level = Math.sin(phase * Math.PI * 2); break;
    case "triangle": level = 1 - 4 * Math.abs(phase - 0.5); break;
    case "sawtooth": level = phase * 2 - 1; break;
    default: level = phase < dutyPercent / 100 ? 1 : -1;
  }
  return offsetV + level * amplitudeVpp / 2;
}
