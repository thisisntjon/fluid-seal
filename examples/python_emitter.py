"""Minimal standalone Python emitter for `fluid-seal check --adapter ... --knockout`."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys


def build_trace(seed: int, mutant: str = "") -> dict:
    cont_hash = hashlib.sha256(f"py-demo:{seed}".encode()).hexdigest()[:16]
    resumed_hash = "drifted000000000" if mutant == "fm002_drop_prng_on_save" else cont_hash
    return {
        "schema": "fluid-trace/v1",
        "target": "fluid-seal-example-python",
        "language": "python",
        "seed": seed,
        "ticks_executed": 0 if mutant == "fm001_inert_loop" else 20,
        "final_state_hash": cont_hash,
        "save_resume_checks": [
            {"tick": 7, "continuous_hash": cont_hash, "resumed_hash": resumed_hash, "prng_steps_after_reload": 13}
        ],
        "work_counters": {
            "actors": 12,
            "los_checks_per_tick": 180 if mutant == "fm006_unwired_spatial_hash" else 28,
            "baseline_max_los_checks": 100,
            "spatial_index_hits": 0 if mutant == "fm006_unwired_spatial_hash" else 12,
        },
        "events": [
            {"tick": 1, "kind": "action", "actor": "sim", "state_delta": mutant != "fm001_inert_loop"},
            {"tick": 2, "kind": "conflict_resolution", "conflict_id": "c1", "resolved": True, "query_view_active": mutant == "fm003_split_read_model_drift", "state_delta": True},
            {"tick": 3, "kind": "stat_roundtrip", "actor": "a0", "stat": "primary", "base_value": 90.0, "clamped_peak": 100.0, "after_remove": 90.0, "state_delta": True},
            {"tick": 4, "kind": "secret_action", "actor": "a0", "witnesses": [], "belief_deltas": {"a1": 1.0} if mutant == "fm004_omniscient_leak" else {}, "state_delta": True},
            {"tick": 5, "kind": "secret_action", "actor": "a0", "witnesses": ["a1"], "belief_deltas": {"a1": 1.0}, "state_delta": True},
            {"tick": 6, "kind": "lease_acquire", "resource": "stove", "actor": "a0", "ttl": 5, "granted": True, "state_delta": True},
            {"tick": 7, "kind": "lease_acquire", "resource": "stove", "actor": "a1", "ttl": 5, "granted": mutant == "fm005_drop_lease_exclusivity", "state_delta": False},
            {"tick": 12, "kind": "lease_expire", "resource": "stove", "actor": "a0"},
            {"tick": 13, "kind": "clue_pickup", "actor": "a0", "clue_id": "ash_1", "clue_count_after": 1, "state_delta": True},
            {"tick": 14, "kind": "clue_pickup", "actor": "a0", "clue_id": "ash_1", "clue_count_after": 2 if mutant == "fm007_repeatable_clue_exploit" else 1, "state_delta": False},
            {"tick": 15, "kind": "reaction_cascade", "max_allowed_depth": 8, "observed_depth": 8, "terminated": True, "state_delta": True},
            {"tick": 16, "kind": "social_stimulus", "actor": "a0", "stimulus": "greet", "delta": 10.0, "state_delta": True},
            {"tick": 17, "kind": "social_stimulus", "actor": "a0", "stimulus": "greet", "delta": 5.0, "state_delta": True},
        ],
        "end_active_leases": 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--emit-trace", action="store_true")
    ap.add_argument("--mutant", default="")
    args = ap.parse_args()
    print(json.dumps(build_trace(args.seed, args.mutant)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
