/** @file Two bounded voltage probes with a runtime-injected endpoint resolver and voltage reader. */
export class ScopeSampler {
  #probes = [];
  #revision = 0;
  #samples = [];
  #dropped = 0;
  #time = -1;

  /** @brief Replace the current configuration atomically after validating every slot.
   * @param revision Host generation echoed by instrument frames.
   * @param probes Two probe slots (or an empty array to stop acquisition).
   * @param resolve Host callback validates the probe and returns its physical endpoint if needed.
   * @return Whether the configuration was accepted.
   */
  configure(revision, probes, resolve) {
    if (!Number.isSafeInteger(revision) || revision < 1 || !Array.isArray(probes) ||
        (probes.length !== 0 && probes.length !== 2)) return false;
    const resolved = probes.map(probe => probe === null ? null : resolve(probe));
    if (resolved.includes(undefined)) return false;
    this.#probes = resolved;
    this.#revision = revision;
    this.#samples = [];
    this.#dropped = 0;
    this.#time = -1;
    return true;
  }

  /** @brief Capture settled terminal voltage at actual engine slice time. */
  sample(timeUs, voltage) {
    if (!this.#probes.some(probe => probe?.componentId)) return;
    if (timeUs < this.#time) {
      this.#samples = [];
      this.#dropped = 0;
    }
    this.#time = timeUs;
    const values = this.#probes.map(probe => probe?.componentId ? voltage(probe.componentId, probe.pinId) : null)
      .map(value => Number.isFinite(value) ? value : null);
    const last = this.#samples.at(-1);
    if (last && last[1] === values[0] && last[2] === values[1]) return;
    if (this.#samples.length === 512) {
      this.#samples.shift();
      this.#dropped++;
    }
    this.#samples.push([timeUs, ...values]);
  }

  /** @brief Drain only the optional instrument data while preserving its configuration. */
  drain() {
    if (!this.#probes.some(Boolean)) return undefined;
    const result = { revision: this.#revision, samples: this.#samples, dropped: this.#dropped };
    this.#samples = [];
    this.#dropped = 0;
    return result;
  }
}
