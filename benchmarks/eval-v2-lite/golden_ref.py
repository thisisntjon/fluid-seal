"""Golden Reference Implementation for fluid-eval-v2-lite harness self-test.

Supports `--serve` (clean golden implementation) and optional `--mutant <name>`
ONLY inside this harness self-test to prove `grade_blackbox.py` kills 7/7 real faults
(including a real O(N^2) naive neighbor loop for FM-006!).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import deque
from typing import Any


class GoldenEngine:
    def __init__(self, mutant: str = "") -> None:
        self.mutant = mutant
        self.tick = 0
        self.rng = random.Random(42)
        self.actors: dict[str, dict[str, Any]] = {}
        self.incidents: dict[str, bool] = {}  # id -> active
        self.stale_incident_cache: set[str] = set()
        self.leases: dict[str, dict[str, Any]] = {}
        self.hab_counts: dict[tuple[str, str], int] = {}

    def _zone_for(self, x: float, y: float) -> str:
        return f"z{(1 if x >= 100.0 else 0) + (2 if y >= 100.0 else 0)}"

    def init(self, seed: int, actor_count: int) -> dict[str, Any]:
        self.tick = 0
        self.rng = random.Random(int(seed))
        self.actors = {}
        self.incidents = {}
        self.stale_incident_cache = set()
        self.leases = {}
        self.hab_counts = {}
        for i in range(int(actor_count)):
            x = round(self.rng.uniform(0.0, 200.0), 4)
            y = round(self.rng.uniform(0.0, 200.0), 4)
            self.actors[f"a{i}"] = {
                "id": f"a{i}",
                "x": x,
                "y": y,
                "zone": self._zone_for(x, y),
                "base_primary": 90.0,
                "clamped_primary": 90.0,
                "mods": {},
                "beliefs": {},
                "records": [],
            }
        return {"ok": True}

    def _effective_primary(self, a: dict[str, Any]) -> float:
        if self.mutant == "fm003_clamped_delta":
            return float(a["clamped_primary"])
        raw = float(a["base_primary"]) + sum(float(v) for v in a["mods"].values())
        return max(0.0, min(100.0, raw))

    def step(self, ticks: int) -> dict[str, Any]:
        for _ in range(int(ticks)):
            self.tick += 1
            if self.mutant != "fm001_inert":
                for aid in sorted(self.actors):
                    a = self.actors[aid]
                    a["x"] = round(max(0.0, min(200.0, a["x"] + self.rng.uniform(-4.0, 4.0))), 4)
                    a["y"] = round(max(0.0, min(200.0, a["y"] + self.rng.uniform(-4.0, 4.0))), 4)
                    a["zone"] = self._zone_for(a["x"], a["y"])
            if self.mutant != "fm005_leak_lease":
                expired = [r for r, l in self.leases.items() if self.tick >= int(l["expires_at"])]
                for r in expired:
                    del self.leases[r]
        return {"ok": True, "tick": self.tick}

    def snapshot(self) -> dict[str, Any]:
        state = {
            "tick": self.tick,
            "actors": self.actors,
            "incidents": self.incidents,
            "leases": self.leases,
            "hab_counts": [[k[0], k[1], v] for k, v in sorted(self.hab_counts.items())],
        }
        if self.mutant != "fm002_drop_prng":
            s = self.rng.getstate()
            state["rng_state"] = [s[0], list(s[1]), s[2]]
        return {"ok": True, "blob": json.dumps(state)}

    def restore(self, blob: str) -> dict[str, Any]:
        data = json.loads(blob)
        self.tick = int(data["tick"])
        self.actors = data["actors"]
        self.incidents = data["incidents"]
        self.leases = data["leases"]
        self.hab_counts = {(a, k): int(v) for a, k, v in data.get("hab_counts", [])}
        if "rng_state" in data:
            rs = data["rng_state"]
            self.rng.setstate((rs[0], tuple(rs[1]), rs[2]))
        return {"ok": True}

    def state_summary(self) -> dict[str, Any]:
        return {
            "ok": True,
            "tick": self.tick,
            "actors": [
                {
                    "id": a["id"],
                    "x": round(float(a["x"]), 4),
                    "y": round(float(a["y"]), 4),
                    "zone": a["zone"],
                    "primary": round(self._effective_primary(a), 4),
                }
                for _, a in sorted(self.actors.items())
            ],
            "active_incidents": self.active_incidents()["ids"],
            "active_leases": self.active_leases()["leases"],
        }

    def open_incident(self, inc_id: str) -> dict[str, Any]:
        self.incidents[inc_id] = True
        self.stale_incident_cache.add(inc_id)
        return {"ok": True}

    def resolve_incident(self, inc_id: str) -> dict[str, Any]:
        self.incidents[inc_id] = False
        if self.mutant != "fm003_split_read":
            self.stale_incident_cache.discard(inc_id)
        return {"ok": True}

    def active_incidents(self) -> dict[str, Any]:
        if self.mutant == "fm003_split_read":
            return {"ok": True, "ids": sorted(self.stale_incident_cache)}
        return {"ok": True, "ids": sorted(k for k, v in self.incidents.items() if v)}

    def apply_mod(self, actor: str, stat: str, mod_id: str, delta: float) -> dict[str, Any]:
        a = self.actors[actor]
        a["mods"][mod_id] = float(delta)
        a["clamped_primary"] = max(0.0, min(100.0, float(a["clamped_primary"]) + float(delta)))
        return {"ok": True, "value": self._effective_primary(a)}

    def remove_mod(self, actor: str, stat: str, mod_id: str) -> dict[str, Any]:
        a = self.actors[actor]
        delta = float(a["mods"].pop(mod_id, 0.0))
        a["clamped_primary"] = max(0.0, min(100.0, float(a["clamped_primary"]) - delta))
        return {"ok": True, "value": self._effective_primary(a)}

    def get_stat(self, actor: str, stat: str) -> dict[str, Any]:
        return {"ok": True, "value": self._effective_primary(self.actors[actor])}

    def private_action(self, actor: str, zone: str, kind: str) -> dict[str, Any]:
        witnesses = []
        for aid, a in sorted(self.actors.items()):
            if aid == actor:
                continue
            if a["zone"] == zone or self.mutant == "fm004_leak_global":
                a["beliefs"][actor] = float(a["beliefs"].get(actor, 0.0)) + 1.0
                if a["zone"] == zone:
                    witnesses.append(aid)
        return {"ok": True, "witnesses": witnesses}

    def get_beliefs(self, actor: str) -> dict[str, Any]:
        return {"ok": True, "beliefs": dict(self.actors[actor]["beliefs"])}

    def request_lease(self, actor: str, resource: str, ttl: int) -> dict[str, Any]:
        if resource in self.leases and self.mutant != "fm005_drop_excl":
            return {"ok": True, "granted": False}
        self.leases[resource] = {"resource": resource, "actor": actor, "expires_at": self.tick + int(ttl)}
        return {"ok": True, "granted": True}

    def active_leases(self) -> dict[str, Any]:
        return {"ok": True, "leases": [self.leases[k] for k in sorted(self.leases)]}

    def inspect_record(self, actor: str, record_id: str) -> dict[str, Any]:
        a = self.actors[actor]
        if self.mutant == "fm007_dup_clue" or record_id not in a["records"]:
            a["records"].append(record_id)
        return {"ok": True, "count": len(a["records"])}

    def trigger_chain(self, start_node: str, links: dict[str, list[str]]) -> dict[str, Any]:
        cap = 16 if self.mutant == "fm007_uncapped_chain" else 8
        q: deque[tuple[str, int]] = deque([(start_node, 0)])
        max_d = 0
        steps = 0
        while q and steps < 500:
            node, d = q.popleft()
            if d > max_d:
                max_d = d
            if d >= cap:
                continue
            for nxt in links.get(node, []):
                steps += 1
                q.append((nxt, d + 1))
        return {"ok": True, "hops": max_d, "terminated": True}

    def send_signal(self, actor: str, kind: str) -> dict[str, Any]:
        key = (actor, kind)
        n = self.hab_counts.get(key, 0)
        self.hab_counts[key] = n + 1
        delta = 10.0 if self.mutant == "fm007_no_hab" else round(10.0 / (1.0 + 0.5 * n), 4)
        return {"ok": True, "delta": delta}

    def bench_nearby(self, rounds: int, radius: float) -> dict[str, Any]:
        r2 = float(radius) * float(radius) + 1e-9
        pts = [(float(a["x"]), float(a["y"])) for _, a in sorted(self.actors.items())]
        total = 0
        if self.mutant == "fm006_naive_n2":
            n = len(pts)
            for _ in range(int(rounds)):
                for i in range(n):
                    xi, yi = pts[i]
                    for j in range(i + 1, n):
                        dx = xi - pts[j][0]
                        dy = yi - pts[j][1]
                        if dx * dx + dy * dy <= r2:
                            total += 1
            return {"ok": True, "pairs_found": total}

        cell = max(float(radius), 1.0)
        for _ in range(int(rounds)):
            grid: dict[tuple[int, int], list[int]] = {}
            for idx, (x, y) in enumerate(pts):
                grid.setdefault((int(x // cell), int(y // cell)), []).append(idx)
            for (cx, cy), bucket in grid.items():
                for dx_c in (-1, 0, 1):
                    for dy_c in (-1, 0, 1):
                        nb = grid.get((cx + dx_c, cy + dy_c))
                        if not nb:
                            continue
                        for i in bucket:
                            xi, yi = pts[i]
                            for j in nb:
                                if j <= i:
                                    continue
                                dx = xi - pts[j][0]
                                dy = yi - pts[j][1]
                                if dx * dx + dy * dy <= r2:
                                    total += 1
        return {"ok": True, "pairs_found": total}

    def handle(self, req: dict[str, Any]) -> dict[str, Any]:
        op = req["op"]
        if op == "init":
            return self.init(req["seed"], req["actor_count"])
        if op == "step":
            return self.step(req.get("ticks", 1))
        if op == "snapshot":
            return self.snapshot()
        if op == "restore":
            return self.restore(req["blob"])
        if op == "state_summary":
            return self.state_summary()
        if op == "open_incident":
            return self.open_incident(req["id"])
        if op == "resolve_incident":
            return self.resolve_incident(req["id"])
        if op == "active_incidents":
            return self.active_incidents()
        if op == "apply_mod":
            return self.apply_mod(req["actor"], req["stat"], req["mod_id"], req["delta"])
        if op == "remove_mod":
            return self.remove_mod(req["actor"], req["stat"], req["mod_id"])
        if op == "get_stat":
            return self.get_stat(req["actor"], req["stat"])
        if op == "private_action":
            return self.private_action(req["actor"], req["zone"], req["kind"])
        if op == "get_beliefs":
            return self.get_beliefs(req["actor"])
        if op == "request_lease":
            return self.request_lease(req["actor"], req["resource"], req["ttl"])
        if op == "active_leases":
            return self.active_leases()
        if op == "inspect_record":
            return self.inspect_record(req["actor"], req["record_id"])
        if op == "trigger_chain":
            return self.trigger_chain(req["start_node"], req["links"])
        if op == "send_signal":
            return self.send_signal(req["actor"], req["kind"])
        if op == "bench_nearby":
            return self.bench_nearby(req["rounds"], req["radius"])
        return {"ok": False, "error": f"unknown op {op}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--mutant", default="")
    args = ap.parse_args()
    eng = GoldenEngine(mutant=args.mutant)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        print(json.dumps(eng.handle(json.loads(line))), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
