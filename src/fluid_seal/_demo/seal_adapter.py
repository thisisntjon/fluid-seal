"""Read-only `fluid-trace/v1` adapter for `examples/spatial-drift-demo/drone_sim.py`.

Maps honestly to the three behavioral cards that directly govern `WarehouseSim`:
  - FM-001: Non-vacuous execution (real ticks stepped, real state hash delta).
  - FM-002: Mid-flight `clone()` determinism across checkpoints after PRNG advances.
  - FM-006: Wired spatial index & deterministic per-tick proximity-check budget.

Supports `--bug {none,clone_drift,unwired_spatial}` and standard `fluid-seal --knockout`
mutants (`fm001_inert_loop`, `fm002_drop_prng_on_save`, `fm006_unwired_spatial_hash`).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEMO_DIR = Path(__file__).resolve().parent
try:
    from fluid_seal._demo.drone_sim import WarehouseSim
except ImportError:
    if str(DEMO_DIR) not in sys.path:
        sys.path.insert(0, str(DEMO_DIR))
    from drone_sim import WarehouseSim  # noqa: E402


def emit_trace(
    *,
    bug: str = "none",
    mutant: str | None = None,
    seed: int = 42,
    num_drones: int = 80,
    num_beacons: int = 80,
) -> dict[str, Any]:
    if mutant == "fm001_inert_loop":
        return {
            "schema": "fluid-trace/v1",
            "target": "warehouse-drone-sim",
            "language": "python",
            "seed": seed,
            "ticks_executed": 0,
            "final_state_hash": "",
            "events": [],
            "save_resume_checks": [],
            "work_counters": {
                "actors": num_drones + num_beacons,
                "los_checks_per_tick": 0.0,
                "baseline_max_los_checks": float((num_drones + num_beacons) * 16),
                "spatial_index_hits": 0,
            },
        }

    bug_clone = bug == "clone_drift" or mutant == "fm002_drop_prng_on_save"
    bug_spatial = bug == "unwired_spatial" or mutant == "fm006_unwired_spatial_hash"

    # 1. FM-001 + FM-006: Active simulation run measuring state deltas & spatial-index work
    sim = WarehouseSim(
        seed=seed,
        num_drones=num_drones,
        num_beacons=num_beacons,
        bug_clone_drift=bug_clone,
        bug_unwired_spatial=bug_spatial,
    )
    h0 = sim.state_hash()
    total_ticks = 20
    total_hits = 0
    total_checks = 0
    for _ in range(total_ticks):
        wc = sim.step()
        total_hits += wc["spatial_index_hits"]
        total_checks += wc["proximity_checks"]
    h_final = sim.state_hash()

    events: list[dict[str, Any]] = [
        {
            "tick": total_ticks,
            "kind": "sim_step",
            "actor": "warehouse_fleet",
            "state_delta": h0 != h_final,
        }
    ]

    # 2. FM-002: Mid-flight clone/resume equivalence at checkpoints (tick 6 and tick 10)
    save_resume_checks: list[dict[str, Any]] = []
    for cp in (6, 10):
        cont = WarehouseSim(
            seed=seed,
            num_drones=num_drones,
            num_beacons=num_beacons,
            bug_clone_drift=bug_clone,
            bug_unwired_spatial=bug_spatial,
        )
        for _ in range(cp):
            cont.step()
        resumed = cont.clone()
        post_steps = 15
        for _ in range(post_steps):
            cont.step()
            resumed.step()
        save_resume_checks.append(
            {
                "tick": cp,
                "continuous_hash": cont.state_hash(),
                "resumed_hash": resumed.state_hash(),
                "prng_steps_after_reload": post_steps,
            }
        )

    actors = num_drones + num_beacons
    avg_checks = round(total_checks / float(total_ticks), 2)
    # Clean O(N) spatial hash inspects ~300-600 candidates/tick at 80+80; O(N*M) scans 6,400/tick
    baseline_cap = float(actors * 10)

    return {
        "schema": "fluid-trace/v1",
        "target": "warehouse-drone-sim",
        "language": "python",
        "seed": seed,
        "ticks_executed": total_ticks,
        "final_state_hash": h_final,
        "events": events,
        "save_resume_checks": save_resume_checks,
        "work_counters": {
            "actors": actors,
            "los_checks_per_tick": avg_checks,
            "baseline_max_los_checks": baseline_cap,
            "spatial_index_hits": total_hits,
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="fluid-seal trace adapter for spatial-drift-demo")
    ap.add_argument("--emit-trace", action="store_true", required=True)
    ap.add_argument("--bug", choices=["none", "clone_drift", "unwired_spatial"], default="none")
    ap.add_argument(
        "--mutant",
        choices=["fm001_inert_loop", "fm002_drop_prng_on_save", "fm006_unwired_spatial_hash"],
        default=None,
    )
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    trace = emit_trace(bug=args.bug, mutant=args.mutant, seed=args.seed)
    print(json.dumps(trace, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
