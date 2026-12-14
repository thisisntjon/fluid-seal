"""Warehouse Drone Fleet Simulator — 100% public MIT example for `fluid-seal`.

Demonstrates three real-world behavioral regressions that ordinary green unit tests
routinely miss, and how `fluid-seal` catches all three deterministically:
  1. `bug_clone_drift` (FM-002): Off-model WeakKeyDictionary cooldown state breaks
     mid-flight `copy.deepcopy()` determinism while fresh tick-0 runs still match.
  2. `bug_unwired_spatial` (FM-006): `SpatialHash` works in isolated unit tests, but
     `step()` linearly scans every drone for every beacon (`O(N*M)` cliff, 0 grid hits).
  3. `bug_epoch_fence` (CapsuleHost monotonic epoch fence): Unfenced state commit
     allows a stale worker from epoch 1 to corrupt state after rollback to epoch 2.

Python 3.11+ standard library only (zero third-party dependencies).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import random
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary


# Intentionally off-model state table used ONLY when `bug_clone_drift=True`.
_OFF_MODEL_COOLDOWNS: WeakKeyDictionary[WarehouseSim, dict[str, int]] = WeakKeyDictionary()


class CountingRegistry(dict):
    """Transparent dict subclass counting full-table `.values()` scans."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.scan_calls = 0
        self.items_scanned = 0

    def values(self):  # type: ignore[override]
        self.scan_calls += 1
        vals = super().values()
        self.items_scanned += len(self)
        return vals


@dataclass
class Drone:
    drone_id: str
    x: float
    y: float
    vx: float
    vy: float
    battery: float = 100.0
    charges: int = 0


@dataclass
class Beacon:
    beacon_id: str
    x: float
    y: float
    radius: float = 3.5


class SpatialHash:
    """Uniform 2D grid index for O(1) expected-time radius queries."""

    def __init__(self, cell_size: float = 4.0) -> None:
        self.cell_size = float(cell_size)
        self.buckets: dict[tuple[int, int], list[Drone]] = {}
        self.query_hits = 0
        self.candidates_checked = 0

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return (int(math.floor(x / self.cell_size)), int(math.floor(y / self.cell_size)))

    def rebuild(self, drones: list[Drone]) -> None:
        self.buckets.clear()
        for d in drones:
            c = self._cell(d.x, d.y)
            self.buckets.setdefault(c, []).append(d)

    def query_radius(self, x: float, y: float, radius: float) -> list[Drone]:
        self.query_hits += 1
        span = int(math.ceil(radius / self.cell_size))
        cx, cy = self._cell(x, y)
        r2 = radius * radius
        found: list[Drone] = []
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                for drone in self.buckets.get((cx + dx, cy + dy), ()):
                    self.candidates_checked += 1
                    ddx = drone.x - x
                    ddy = drone.y - y
                    if ddx * ddx + ddy * ddy <= r2:
                        found.append(drone)
        return found


class WarehouseSim:
    """Deterministic 2D warehouse drone fleet simulator."""

    def __init__(
        self,
        *,
        seed: int = 42,
        num_drones: int = 80,
        num_beacons: int = 80,
        width: float = 64.0,
        height: float = 64.0,
        bug_clone_drift: bool = False,
        bug_unwired_spatial: bool = False,
    ) -> None:
        self.seed = int(seed)
        self.width = float(width)
        self.height = float(height)
        self.bug_clone_drift = bool(bug_clone_drift)
        self.bug_unwired_spatial = bool(bug_unwired_spatial)
        self.rng = random.Random(self.seed)
        self.tick = 0
        self.drones: CountingRegistry = CountingRegistry()
        self.beacons: list[Beacon] = []
        self.grid = SpatialHash(cell_size=4.0)
        self._in_model_cooldowns: dict[str, int] = {}

        if self.bug_clone_drift:
            _OFF_MODEL_COOLDOWNS[self] = {}

        for i in range(num_drones):
            did = f"d{i:03d}"
            angle = self.rng.uniform(0.0, 2.0 * math.pi)
            speed = self.rng.uniform(0.6, 1.4)
            self.drones[did] = Drone(
                drone_id=did,
                x=self.rng.uniform(1.0, self.width - 1.0),
                y=self.rng.uniform(1.0, self.height - 1.0),
                vx=math.cos(angle) * speed,
                vy=math.sin(angle) * speed,
                battery=self.rng.uniform(45.0, 95.0),
            )
            self._cooldown_map()[did] = self.rng.randint(0, 3)

        for j in range(num_beacons):
            self.beacons.append(
                Beacon(
                    beacon_id=f"b{j:03d}",
                    x=self.rng.uniform(2.0, self.width - 2.0),
                    y=self.rng.uniform(2.0, self.height - 2.0),
                    radius=3.5,
                )
            )

    def _cooldown_map(self) -> dict[str, int]:
        if self.bug_clone_drift:
            tbl = _OFF_MODEL_COOLDOWNS.get(self)
            if tbl is None:
                tbl = {}
                _OFF_MODEL_COOLDOWNS[self] = tbl
            return tbl
        return self._in_model_cooldowns

    def step(self) -> dict[str, int]:
        """Advance simulation by one tick and return per-tick work counters."""
        self.tick += 1
        cooldowns = self._cooldown_map()
        drone_list = list(self.drones.values())
        # Reset counters AFTER taking snapshot so we measure proximity-query work cleanly
        self.drones.scan_calls = 0
        self.drones.items_scanned = 0
        hits_before = self.grid.query_hits
        cands_before = self.grid.candidates_checked

        for d in drone_list:
            d.x += d.vx
            d.y += d.vy
            if d.x < 0.0 or d.x > self.width:
                d.vx = -d.vx
                d.x = max(0.0, min(self.width, d.x))
            if d.y < 0.0 or d.y > self.height:
                d.vy = -d.vy
                d.y = max(0.0, min(self.height, d.y))
            d.battery = max(5.0, d.battery - 0.75)
            rem = cooldowns.get(d.drone_id, 0)
            if rem > 0:
                cooldowns[d.drone_id] = rem - 1

        if not self.bug_unwired_spatial:
            self.grid.rebuild(drone_list)

        for b in self.beacons:
            if self.bug_unwired_spatial:
                # Planted regression: bypasses SpatialHash and scans all drones linearly
                r2 = b.radius * b.radius
                nearby = [
                    d
                    for d in self.drones.values()
                    if (d.x - b.x) * (d.x - b.x) + (d.y - b.y) * (d.y - b.y) <= r2
                ]
            else:
                nearby = self.grid.query_radius(b.x, b.y, b.radius)

            for d in nearby:
                if cooldowns.get(d.drone_id, 0) == 0:
                    boost = 8.0 + self.rng.uniform(0.0, 2.0)
                    d.battery = min(100.0, d.battery + boost)
                    d.charges += 1
                    cooldowns[d.drone_id] = 4

        work_checks = (
            self.drones.items_scanned
            if self.bug_unwired_spatial
            else (self.grid.candidates_checked - cands_before)
        )
        return {
            "tick": self.tick,
            "spatial_index_hits": self.grid.query_hits - hits_before,
            "proximity_checks": work_checks,
        }

    def clone(self) -> WarehouseSim:
        """Clone simulation mid-flight (e.g. for rewind, branch search, or checkpointing)."""
        return copy.deepcopy(self)

    def state_hash(self) -> str:
        """Return canonical 32-char SHA-256 of authoritative drone state."""
        rows = [
            (
                d.drone_id,
                round(d.x, 4),
                round(d.y, 4),
                round(d.battery, 3),
                d.charges,
            )
            for d in sorted(self.drones.values(), key=lambda x: x.drone_id)
        ]
        payload = {"tick": self.tick, "drones": rows}
        return hashlib.sha256(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()[:32]


def commit_snapshot_to_host(
    host: Any,
    slot_name: str,
    *,
    expected_epoch: int,
    sim_tick: int,
    summary: dict[str, Any],
    bug_epoch_fence: bool = False,
) -> int:
    """Commit external simulation snapshot to CapsuleHost.

    When `bug_epoch_fence=False`, uses `host.commit_external_state(..., expected_epoch=...)`,
    which enforces the monotonic epoch fence and raises `StaleEpochError` on stale epochs.
    When `bug_epoch_fence=True`, simulates a buggy bypass that writes directly to SQLite
    without checking `expected_epoch`, silently corrupting state after a rollback.
    """
    if not bug_epoch_fence:
        return int(
            host.commit_external_state(
                slot_name,
                expected_epoch=expected_epoch,
                sim_tick=sim_tick,
                summary=summary,
            )
        )

    # Planted regression: direct unfenced SQLite write ignores monotonic epoch authority
    row = host.conn.execute(
        "SELECT ver FROM essential_state WHERE slot = ?", (slot_name,)
    ).fetchone()
    next_ver = (int(row[0]) + 1) if row else 1
    host.conn.execute(
        "INSERT OR REPLACE INTO essential_state (slot, tick, ver, summary) VALUES (?, ?, ?, ?)",
        (slot_name, int(sim_tick), next_ver, json.dumps(summary, sort_keys=True)),
    )
    host.conn.commit()
    return next_ver
