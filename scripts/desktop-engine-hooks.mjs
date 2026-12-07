/** @file Add the desktop-only network solver extension to the imported circuit engine. */

/** @brief Keep the upstream resistive path as default and allow oriented DC voltage drops. */
export function addDesktopSolverHooks(source) {
  const replacements = [
    [
      "        row[index.get(n)] += g;\n        if (fixed.has(other)) row[unknown.length] += g * fixed.get(other);",
      "        row[index.get(n)] += g;\n        row[unknown.length] += (b.a === n ? 1 : -1) * g * (b.voltageDrop ?? 0);\n        if (fixed.has(other)) row[unknown.length] += g * fixed.get(other);",
    ],
    [
      "      currents[b.id] = (volts[b.a] - volts[b.b]) / b.ohms;",
      "      currents[b.id] = (volts[b.a] - volts[b.b] - (b.voltageDrop ?? 0)) / b.ohms;",
    ],
    [
      "    const dc = solveDc(nodes, Object.fromEntries(drivers), branches);",
      "    const dc = this.solveNetwork(nodes, Object.fromEntries(drivers), branches);",
    ],
    [
      "  connected(c, p, boardPin) {",
      "  /** @brief Resolve the electrical network. Desktop subclasses may add circuit branches. */\n  solveNetwork(nodes, drivers, branches) {\n    return solveDc(nodes, drivers, branches);\n  }\n  connected(c, p, boardPin) {",
    ],
  ];
  for (const [previous, updated] of replacements) {
    if (source.indexOf(previous) < 0 || source.indexOf(previous) !== source.lastIndexOf(previous))
      throw new Error("Imported CircuitRuntime changed. Review its desktop network extension before bundling.");
    source = source.replace(previous, updated);
  }
  return source;
}
