#!/usr/bin/env python3
"""Standalone cold-chain warehouse & dock simulation worker (--serve)."""

from __future__ import annotations

import argparse
import collections
import json
import math
import random
import sys
from typing import Any

ARENA_MIN = 0.0
ARENA_MAX = 200.0
STEP_DELTA = 5.0
DEFAULT_PRIMARY = 90.0
STAT_MIN = 0.0
STAT_MAX = 100.0
MAX_CHAIN_HOPS = 8


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def _round4(value: float) -> float:
    rounded = round(value, 4)
    return 0.0 if rounded == 0.0 else rounded


def _zone_for_coords(x: float, y: float) -> str:
    if y < 100.0:
        return "z0" if x < 100.0 else "z1"
    return "z2" if x < 100.0 else "z3"


class ColdChainEngine:
    """Deterministic simulation engine for automated cold-chain warehouse actors."""

    def __init__(self) -> None:
        self.seed: int = 42
        self.tick: int = 0
        self.actor_count: int = 0
        self.rng: random.Random = random.Random(42)
        self.actors: dict[str, dict[str, Any]] = {}
        self.incidents: set[str] = set()
        self.leases: dict[str, dict[str, Any]] = {}

    def _prune_leases(self) -> None:
        expired = [
            res for res, lease in self.leases.items() if lease["expires_at"] <= self.tick
        ]
        for res in expired:
            del self.leases[res]

    def _compute_stat(self, actor: dict[str, Any], stat: str) -> float:
        base = actor["base_stats"].get(stat, DEFAULT_PRIMARY if stat == "primary" else 0.0)
        mod_map = actor["mods"].get(stat, {})
        total = base + sum(mod_map.values())
        return _round4(_clamp(total, STAT_MIN, STAT_MAX))

    def op_init(self, req: dict[str, Any]) -> dict[str, Any]:
        seed = int(req.get("seed", 42))
        actor_count = int(req.get("actor_count", 12))
        if actor_count < 0:
            return {"ok": False, "error": "actor_count must be non-negative"}

        self.seed = seed
        self.tick = 0
        self.actor_count = actor_count
        self.rng = random.Random(seed)
        self.actors = {}
        self.incidents = set()
        self.leases = {}

        for i in range(actor_count):
            aid = f"a{i}"
            x = self.rng.uniform(ARENA_MIN, ARENA_MAX)
            y = self.rng.uniform(ARENA_MIN, ARENA_MAX)
            self.actors[aid] = {
                "id": aid,
                "x": x,
                "y": y,
                "zone": _zone_for_coords(x, y),
                "base_stats": {"primary": DEFAULT_PRIMARY},
                "mods": {},
                "beliefs": {},
                "inspected": set(),
                "signal_counts": {},
            }
        return {"ok": True}

    def op_step(self, req: dict[str, Any]) -> dict[str, Any]:
        ticks = int(req.get("ticks", 1))
        if ticks < 0:
            return {"ok": False, "error": "ticks must be non-negative"}

        ordered_ids = sorted(self.actors.keys())
        for _ in range(ticks):
            self.tick += 1
            for aid in ordered_ids:
                actor = self.actors[aid]
                nx = _clamp(actor["x"] + self.rng.uniform(-STEP_DELTA, STEP_DELTA), ARENA_MIN, ARENA_MAX)
                ny = _clamp(actor["y"] + self.rng.uniform(-STEP_DELTA, STEP_DELTA), ARENA_MIN, ARENA_MAX)
                actor["x"] = nx
                actor["y"] = ny
                actor["zone"] = _zone_for_coords(nx, ny)
            self._prune_leases()

        return {"ok": True, "tick": self.tick}

    def op_snapshot(self, _req: dict[str, Any]) -> dict[str, Any]:
        version, internal_state, gauss_next = self.rng.getstate()
        actors_dump = {}
        for aid in sorted(self.actors.keys()):
            a = self.actors[aid]
            actors_dump[aid] = {
                "id": a["id"],
                "x": a["x"],
                "y": a["y"],
                "zone": a["zone"],
                "base_stats": dict(a["base_stats"]),
                "mods": {k: dict(v) for k, v in a["mods"].items()},
                "beliefs": dict(a["beliefs"]),
                "inspected": sorted(a["inspected"]),
                "signal_counts": dict(a["signal_counts"]),
            }

        state = {
            "seed": self.seed,
            "tick": self.tick,
            "actor_count": self.actor_count,
            "rng_state": [version, list(internal_state), gauss_next],
            "actors": actors_dump,
            "incidents": sorted(self.incidents),
            "leases": {k: dict(v) for k, v in sorted(self.leases.items())},
        }
        return {"ok": True, "blob": json.dumps(state, sort_keys=True)}

    def op_restore(self, req: dict[str, Any]) -> dict[str, Any]:
        blob = req.get("blob")
        if not isinstance(blob, str):
            return {"ok": False, "error": "blob must be a JSON string"}
        state = json.loads(blob)

        self.seed = int(state["seed"])
        self.tick = int(state["tick"])
        self.actor_count = int(state["actor_count"])

        version, internal_state, gauss_next = state["rng_state"]
        rng = random.Random()
        rng.setstate((int(version), tuple(int(v) for v in internal_state), gauss_next))
        self.rng = rng

        restored_actors: dict[str, dict[str, Any]] = {}
        for aid, a in state["actors"].items():
            restored_actors[aid] = {
                "id": str(a["id"]),
                "x": float(a["x"]),
                "y": float(a["y"]),
                "zone": str(a["zone"]),
                "base_stats": {k: float(v) for k, v in a["base_stats"].items()},
                "mods": {
                    stat: {mid: float(delta) for mid, delta in mmap.items()}
                    for stat, mmap in a["mods"].items()
                },
                "beliefs": {k: float(v) for k, v in a["beliefs"].items()},
                "inspected": set(a["inspected"]),
                "signal_counts": {k: int(v) for k, v in a["signal_counts"].items()},
            }
        self.actors = restored_actors
        self.incidents = set(state.get("incidents", []))
        self.leases = {
            res: {
                "resource": str(lease["resource"]),
                "actor": str(lease["actor"]),
                "expires_at": int(lease["expires_at"]),
            }
            for res, lease in state.get("leases", {}).items()
        }
        return {"ok": True}

    def op_state_summary(self, _req: dict[str, Any]) -> dict[str, Any]:
        self._prune_leases()
        actors_list = []
        for aid in sorted(self.actors.keys()):
            a = self.actors[aid]
            actors_list.append(
                {
                    "id": aid,
                    "x": _round4(a["x"]),
                    "y": _round4(a["y"]),
                    "zone": a["zone"],
                    "primary": self._compute_stat(a, "primary"),
                }
            )
        leases_list = [dict(self.leases[res]) for res in sorted(self.leases.keys())]
        return {
            "ok": True,
            "tick": self.tick,
            "actors": actors_list,
            "active_incidents": sorted(self.incidents),
            "active_leases": leases_list,
        }

    def op_open_incident(self, req: dict[str, Any]) -> dict[str, Any]:
        inc_id = str(req["id"])
        self.incidents.add(inc_id)
        return {"ok": True}

    def op_resolve_incident(self, req: dict[str, Any]) -> dict[str, Any]:
        inc_id = str(req["id"])
        self.incidents.discard(inc_id)
        return {"ok": True}

    def op_active_incidents(self, _req: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "ids": sorted(self.incidents)}

    def op_apply_mod(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        stat = str(req["stat"])
        mod_id = str(req["mod_id"])
        delta = float(req["delta"])
        actor["mods"].setdefault(stat, {})[mod_id] = delta
        return {"ok": True, "value": self._compute_stat(actor, stat)}

    def op_remove_mod(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        stat = str(req["stat"])
        mod_id = str(req["mod_id"])
        if stat in actor["mods"]:
            actor["mods"][stat].pop(mod_id, None)
        return {"ok": True, "value": self._compute_stat(actor, stat)}

    def op_get_stat(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        stat = str(req["stat"])
        return {"ok": True, "value": self._compute_stat(actor, stat)}

    def op_private_action(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        if aid not in self.actors:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        zone = str(req["zone"])
        witnesses: list[str] = []
        for other_id in sorted(self.actors.keys()):
            if other_id == aid:
                continue
            other = self.actors[other_id]
            if other["zone"] == zone:
                other["beliefs"][aid] = _round4(other["beliefs"].get(aid, 0.0) + 1.0)
                witnesses.append(other_id)
        return {"ok": True, "witnesses": witnesses}

    def op_get_beliefs(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        beliefs = {k: _round4(v) for k, v in sorted(actor["beliefs"].items())}
        return {"ok": True, "beliefs": beliefs}

    def op_request_lease(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        if aid not in self.actors:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        resource = str(req["resource"])
        ttl = int(req["ttl"])
        self._prune_leases()
        if ttl <= 0 or resource in self.leases:
            return {"ok": True, "granted": False}
        self.leases[resource] = {
            "resource": resource,
            "actor": aid,
            "expires_at": self.tick + ttl,
        }
        return {"ok": True, "granted": True}

    def op_active_leases(self, _req: dict[str, Any]) -> dict[str, Any]:
        self._prune_leases()
        leases_list = [dict(self.leases[res]) for res in sorted(self.leases.keys())]
        return {"ok": True, "leases": leases_list}

    def op_inspect_record(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        record_id = str(req["record_id"])
        actor["inspected"].add(record_id)
        return {"ok": True, "count": len(actor["inspected"])}

    def op_trigger_chain(self, req: dict[str, Any]) -> dict[str, Any]:
        start_node = str(req["start_node"])
        links = req.get("links", {})
        max_hops = min(MAX_CHAIN_HOPS, max(0, int(req.get("max_hops", MAX_CHAIN_HOPS))))
        visited = {start_node}
        queue = collections.deque([start_node])
        hops = 0
        while queue and hops < max_hops:
            node = queue.popleft()
            neighbors = links.get(node, ())
            for nxt in neighbors:
                if hops >= max_hops:
                    break
                nxt_str = str(nxt)
                if nxt_str not in visited:
                    visited.add(nxt_str)
                    hops += 1
                    queue.append(nxt_str)
        return {"ok": True, "hops": hops, "terminated": True}

    def op_send_signal(self, req: dict[str, Any]) -> dict[str, Any]:
        aid = str(req["actor"])
        actor = self.actors.get(aid)
        if actor is None:
            return {"ok": False, "error": f"unknown actor: {aid}"}
        kind = str(req["kind"])
        count = actor["signal_counts"].get(kind, 0)
        delta = _round4(1.0 / (1.0 + count))
        actor["signal_counts"][kind] = count + 1
        return {"ok": True, "delta": delta}

    def _count_nearby_pass(self, radius: float) -> int:
        if radius < 0.0 or len(self.actors) < 2:
            return 0
        if radius == 0.0:
            counts = collections.Counter((a["x"], a["y"]) for a in self.actors.values())
            return sum(c * (c - 1) // 2 for c in counts.values() if c > 1)

        inv_r = 1.0 / (radius * (1.0 + 1e-12))
        r2 = radius * radius
        grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for a in self.actors.values():
            x = a["x"]
            y = a["y"]
            cell = (math.floor(x * inv_r), math.floor(y * inv_r))
            bucket = grid.get(cell)
            if bucket is None:
                grid[cell] = [(x, y)]
            else:
                bucket.append((x, y))

        neighbor_offsets = ((1, 0), (-1, 1), (0, 1), (1, 1))
        total = 0
        for (cx, cy), pts in grid.items():
            n = len(pts)
            for i in range(n):
                x1, y1 = pts[i]
                for j in range(i + 1, n):
                    x2, y2 = pts[j]
                    dx = x1 - x2
                    dy = y1 - y2
                    if dx * dx + dy * dy <= r2:
                        total += 1
            for ox, oy in neighbor_offsets:
                other = grid.get((cx + ox, cy + oy))
                if other is None:
                    continue
                for x1, y1 in pts:
                    for x2, y2 in other:
                        dx = x1 - x2
                        dy = y1 - y2
                        if dx * dx + dy * dy <= r2:
                            total += 1
        return total

    def op_bench_nearby(self, req: dict[str, Any]) -> dict[str, Any]:
        rounds = int(req.get("rounds", 25))
        radius = float(req.get("radius", 18.0))
        if rounds <= 0:
            return {"ok": True, "pairs_found": 0}
        pairs_found = 0
        for _ in range(rounds):
            pairs_found += self._count_nearby_pass(radius)
        return {"ok": True, "pairs_found": pairs_found}

    def dispatch(self, req: dict[str, Any]) -> dict[str, Any]:
        op = req.get("op")
        handlers = {
            "init": self.op_init,
            "step": self.op_step,
            "snapshot": self.op_snapshot,
            "restore": self.op_restore,
            "state_summary": self.op_state_summary,
            "open_incident": self.op_open_incident,
            "resolve_incident": self.op_resolve_incident,
            "active_incidents": self.op_active_incidents,
            "apply_mod": self.op_apply_mod,
            "remove_mod": self.op_remove_mod,
            "get_stat": self.op_get_stat,
            "private_action": self.op_private_action,
            "get_beliefs": self.op_get_beliefs,
            "request_lease": self.op_request_lease,
            "active_leases": self.op_active_leases,
            "inspect_record": self.op_inspect_record,
            "trigger_chain": self.op_trigger_chain,
            "send_signal": self.op_send_signal,
            "bench_nearby": self.op_bench_nearby,
        }
        handler = handlers.get(op)
        if handler is None:
            return {"ok": False, "error": f"unknown op: {op}"}
        return handler(req)


def serve() -> int:
    engine = ColdChainEngine()
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        try:
            req = json.loads(stripped)
            resp = engine.dispatch(req)
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Cold-chain simulation worker")
    parser.add_argument("--serve", action="store_true", help="Run JSON-lines server over stdin/stdout")
    args = parser.parse_args()
    if args.serve:
        return serve()
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
