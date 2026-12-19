"""Standard developer unit-test suite for `drone_sim.py`.

Notice why every test here looks sensible yet passes 100% GREEN even when all three
behavioral regressions (`DEMO_BUG_CLONE_DRIFT`, `DEMO_BUG_UNWIRED_SPATIAL`,
`DEMO_BUG_EPOCH_FENCE`) are active:
  - `test_spatial_hash_in_isolation` tests `SpatialHash` directly, never catching
    that `WarehouseSim.step()` forgot to call it.
  - `test_fresh_run_determinism` compares two fresh tick-0 runs, never catching
    off-model WeakKeyDictionary state lost during mid-flight `clone()`.
  - `test_single_epoch_commit` commits once in epoch 1, never testing stale-epoch
    rejection after a rollback advances epoch 1 -> 2.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
PKG_SRC = DEMO_DIR.parent.parent
if str(DEMO_DIR) not in sys.path:
    sys.path.insert(0, str(DEMO_DIR))
if (
    not os.environ.get("FLUID_SEAL_TEST_INSTALLED")
    and PKG_SRC.name == "src"
    and (PKG_SRC / "fluid_seal" / "__init__.py").is_file()
):
    if str(PKG_SRC) not in sys.path:
        sys.path.insert(0, str(PKG_SRC))

from drone_sim import Drone, SpatialHash, WarehouseSim, commit_snapshot_to_host  # noqa: E402
from fluid_seal.capsule import CapsuleHost  # noqa: E402


def _flag(name: str) -> bool:
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "yes")


class WarehouseUnitTests(unittest.TestCase):
    def test_spatial_hash_in_isolation(self) -> None:
        grid = SpatialHash(cell_size=4.0)
        drones = [
            Drone("d0", 10.0, 10.0, 0.0, 0.0),
            Drone("d1", 11.5, 10.5, 0.0, 0.0),
            Drone("d2", 50.0, 50.0, 0.0, 0.0),
        ]
        grid.rebuild(drones)
        near = grid.query_radius(10.0, 10.0, 3.0)
        self.assertEqual({d.drone_id for d in near}, {"d0", "d1"})
        self.assertGreater(grid.query_hits, 0)

    def test_fresh_run_determinism_from_tick_zero(self) -> None:
        bug_clone = _flag("DEMO_BUG_CLONE_DRIFT")
        bug_spatial = _flag("DEMO_BUG_UNWIRED_SPATIAL")
        sim_a = WarehouseSim(seed=42, num_drones=20, num_beacons=20, bug_clone_drift=bug_clone, bug_unwired_spatial=bug_spatial)
        sim_b = WarehouseSim(seed=42, num_drones=20, num_beacons=20, bug_clone_drift=bug_clone, bug_unwired_spatial=bug_spatial)
        for _ in range(12):
            sim_a.step()
            sim_b.step()
        self.assertEqual(sim_a.state_hash(), sim_b.state_hash())

    def test_small_fleet_bounds_and_battery_smoke(self) -> None:
        bug_clone = _flag("DEMO_BUG_CLONE_DRIFT")
        bug_spatial = _flag("DEMO_BUG_UNWIRED_SPATIAL")
        sim = WarehouseSim(seed=7, num_drones=12, num_beacons=12, bug_clone_drift=bug_clone, bug_unwired_spatial=bug_spatial)
        for _ in range(8):
            sim.step()
        for d in sim.drones.values():
            self.assertGreaterEqual(d.x, 0.0)
            self.assertLessEqual(d.x, sim.width)
            self.assertGreaterEqual(d.battery, 5.0)
            self.assertLessEqual(d.battery, 100.0)

    def test_single_epoch_snapshot_commit(self) -> None:
        bug_epoch = _flag("DEMO_BUG_EPOCH_FENCE")
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            worker_path = td_p / "minimal_capsule.py"
            worker_path.write_text(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    if line.strip(): print(json.dumps({'ok': True, 'tick': 1, 'actors': []}), flush=True)\n",
                encoding="utf-8",
            )
            host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
            try:
                cap = host.ingest_capsule(worker_path, "python")
                reg = host.register_slot("warehouse", cap, verify=False)
                self.assertTrue(reg["registered"])
                ver = commit_snapshot_to_host(
                    host,
                    "warehouse",
                    expected_epoch=host.slots["warehouse"].epoch,
                    sim_tick=5,
                    summary={"tick": 5, "drones": 12},
                    bug_epoch_fence=bug_epoch,
                )
                self.assertGreaterEqual(ver, 1)
                summary, tick, _ = host.read_state("warehouse")
                self.assertEqual(tick, 5)
                self.assertEqual(summary["drones"], 12)
            finally:
                host.close()


if __name__ == "__main__":
    unittest.main()
