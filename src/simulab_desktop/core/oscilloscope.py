"""@brief Bounded, Qt-free acquisition for simulator instrument snapshots."""

from bisect import bisect_left
from collections import Counter, deque
from dataclasses import dataclass
from math import isfinite
from typing import Literal

from .inline_tools import inline_terminal_aliases
from .ports import PORT_KINDS, named_port_groups

Sample = tuple[float, float | None]


@dataclass(frozen=True)
class Probe:
    """@brief Identify an emulator output or one modeled circuit terminal."""

    mode: Literal["gpio", "terminal"]
    pin: str
    component: str = ""

    def command(self) -> dict:
        """@brief Encode the stable wire protocol selector for this probe."""
        query = {"mode": self.mode, "pinId": self.pin}
        if self.mode == "terminal":
            query["componentId"] = self.component
        return query


def available_probes(project: dict, expanded: dict, pins) -> list[tuple[str, Probe]]:
    """@brief Build probe choices from the visible circuit and its runtime projection.
    @param project Original named terminals and display labels.
    @param expanded Runtime circuit with actual engine terminal identities.
    @param pins Injected catalogue reader accepting a part kind.
    """
    parts = {part["id"]: part for part in expanded["components"]}
    endpoint_aliases = inline_terminal_aliases(project["components"])
    for group in named_port_groups(project["components"]).values():
        endpoint_aliases.update(((identity, "P"), (group[0], "J")) for identity in group)
    for part in project["components"]:
        if part["kind"] in PORT_KINDS:
            endpoint_aliases.setdefault((part["id"], "P"), (part["id"], "J"))
    for row in expanded.get("desktopDevices", ()):
        identity = row["id"]
        if row["kind"] == "dc-supply":
            endpoint_aliases[identity, "POS"] = (identity, "J")
            endpoint_aliases[identity, "NEG"] = (row["negative"], "J")
        elif row["kind"] == "changeover-switch":
            for index, path in enumerate(row["paths"], 1):
                suffix = str(index) if len(row["paths"]) == 2 else ""
                endpoint_aliases[identity, f"COM{suffix}"] = (path["make"], "1")
                endpoint_aliases[identity, f"NO{suffix}"] = (path["make"], "2")
                endpoint_aliases[identity, f"NC{suffix}"] = (path["break"], "2")
        elif row["kind"] == "relay-dpdt":
            for pin in ("COM", "NC", "NO"):
                endpoint_aliases[identity, pin + "1"] = (identity, pin)
                endpoint_aliases[identity, pin + "2"] = (row["follower"], pin)

    def physical(part):
        return [pin for pin in pins(part["kind"])
                if pin.get("schematicOnly") is not True and not pin["electricalType"].startswith("virtual-")]

    engine_pins = {identity: {pin["id"] for pin in physical(part)} for identity, part in parts.items()}
    outputs, terminals = [], []
    counts = {}
    for part in project["components"]:
        label = part["label"]
        counts[label] = counts.get(label, 0) + 1
        numbered_label = label if counts[label] == 1 else f"{label} ({counts[label]})"
        identity = part["id"]
        engine_kind = parts.get(identity, {}).get("kind")
        part_pins = physical(part)
        label_uses = Counter(pin["label"] for pin in part_pins)
        for pin in part_pins:
            pin_id, pin_label = pin["id"], pin["label"]
            endpoint = endpoint_aliases.get((identity, pin_id), (identity, pin_id))
            if endpoint[1] in engine_pins.get(endpoint[0], ()):
                terminal_label = pin_label if label_uses[pin_label] == 1 else f"{pin_label} ({pin_id})"
                terminals.append((f"{numbered_label} · {terminal_label}", Probe("terminal", endpoint[1], endpoint[0])))
            if (engine_kind in {"uno", "nano", "mega2560"} and pin["electricalType"] != "adc-only-unimplemented"
                    and pin_id[:1] in {"D", "A"} and pin_id[1:].isdigit()):
                outputs.append((f"GPIO output · {pin_id}", Probe("gpio", pin_id)))
            elif engine_kind == "yd-esp32-s3":
                gpio = {"TX": "43", "RX": "44"}.get(pin_label, pin_label)
                if gpio.isascii() and gpio.isdigit():
                    outputs.append((f"GPIO output · GPIO{gpio}", Probe("gpio", f"GPIO{gpio}")))
    return outputs + terminals


def wired_scope_probes(expanded: dict, identifier: str) -> tuple[Probe | None, Probe | None]:
    """@brief Bind the two inputs to their passive projected junctions when wired."""
    channels = next((row["channels"] for row in expanded.get("desktopDevices", ())
                     if row["kind"] == "oscilloscope" and row["id"] == identifier), ())
    if not channels:
        return None, None
    wired = {(wire[end]["componentId"], wire[end]["pinId"])
             for wire in expanded["wires"] for end in ("from", "to")}
    first, second = (Probe("terminal", "J", channel) if (channel, "J") in wired else None
                     for channel in channels)
    return first, second


def measure_trace(samples: tuple[Sample, ...]) -> tuple[float | None, float | None, int]:
    """@brief Derive peak-to-peak, rising-edge frequency and pulse count from acquired samples."""
    known = [value for _, value in samples if value is not None]
    if not known:
        return None, None, 0
    low, high = min(known), max(known)
    threshold = (low + high) / 2
    previous = None
    rises, periods, last = 0, [], None
    for time, value in samples:
        if value is None:
            previous = last = None
            continue
        if previous is not None and previous < threshold <= value:
            rises += 1
            if last is not None and time > last:
                periods.append(time - last)
            last = time
        previous = value
    frequency = 1e6 * len(periods) / sum(periods) if periods else None
    return high - low, frequency, rises


@dataclass(frozen=True)
class TraceView:
    """@brief Immutable screen window with real simulated time and optional voltage samples."""

    start_us: float
    now_us: float | None
    channels: tuple[tuple[Sample, ...], ...]
    dropped: int


class ScopeCapture:
    """@brief Reconstruct stepped traces from engine events and bounded terminal samples.

    @param capacity Maximum retained distinct samples per channel.
    """

    def __init__(self, capacity: int = 8192):
        if capacity < 2:
            raise ValueError("Scope capture needs storage for at least two samples per channel.")
        self._channels: tuple[deque[Sample], ...] = tuple(deque(maxlen=capacity) for _ in range(2))
        self._probes: tuple[Probe | None, ...] = (None, None)
        self._revision = 0
        self._session = None
        self.clear()

    def configure(self, revision: int, probes: tuple[Probe | None, ...]) -> None:
        """@brief Apply a new probe configuration and discard data from previous wiring."""
        if len(probes) != 2:
            raise ValueError("Scope needs exactly two channel slots.")
        self._revision = revision
        self._probes = probes
        self.clear()

    def clear(self) -> None:
        """@brief Clear recorded points while retaining the selected probes."""
        self._time = None
        self._dropped = 0
        for channel in self._channels:
            channel.clear()

    @staticmethod
    def _append(channel: deque[Sample], time_us: float, volts: float | None) -> None:
        if channel and (time_us < channel[-1][0] or volts == channel[-1][1]):
            return
        channel.append((time_us, volts))

    def ingest(self, reply: dict) -> bool:
        """@brief Consume the matching snapshot only. The first frame anchors a new acquisition.
        @param reply Versioned reply from the host's current runtime transport.
        @return True when the reply supplied new scope timing data.
        """
        scope = reply.get("oscilloscope")
        if not scope or scope.get("revision") != self._revision:
            return False
        snapshot = reply["snapshot"]
        time_us, cycles = snapshot["timeMicros"], snapshot["cycles"]
        if self._session != reply.get("session") or (self._time is not None and time_us < self._time):
            self.clear()
            self._session = reply.get("session")
        esp32 = reply.get("target") == "esp32s3"
        supply = 3.3 if esp32 else 5
        clock_us = time_us / cycles if cycles else 0
        dropped = scope.get("dropped", 0)
        self._dropped += dropped
        for index, probe in enumerate(self._probes):
            if probe is None:
                continue
            channel = self._channels[index]
            if probe.mode == "terminal":
                if dropped and self._time is not None:
                    self._append(channel, self._time, None)
                for row in scope.get("samples", ()):
                    timestamp, volts = row[0], row[index + 1]
                    if (self._time is None or timestamp >= self._time) and timestamp <= time_us:
                        volts = volts if isinstance(volts, (int, float)) and isfinite(volts) else None
                        self._append(channel, timestamp, volts)
                continue
            if self._time is not None:
                for edge in snapshot.get("transitions", ()):
                    if edge["pin"] == probe.pin:
                        timestamp = min(time_us, edge["cycle"] * clock_us)
                        if timestamp >= self._time:
                            level = edge["level"]
                            self._append(channel, timestamp, (level * supply) if level in (0, 1) else None)
            level = snapshot.get("gpio", {}).get(probe.pin)
            self._append(channel, time_us, (level * supply) if level in (0, 1) else None)
        self._time = time_us
        return True

    def view(self, span_us: float) -> TraceView:
        """@brief Copy a rolling time window, retaining the known level at its left boundary."""
        if not isfinite(span_us) or span_us <= 0:
            raise ValueError("Scope window must be a positive period of simulated time.")
        start = max(0.0, (self._time or 0) - span_us)
        visible = []
        for channel in self._channels:
            points = tuple(channel)
            before = bisect_left(points, start, key=lambda sample: sample[0])
            visible.append(points[max(0, before - 1):])
        return TraceView(start, self._time, tuple(visible), self._dropped)
