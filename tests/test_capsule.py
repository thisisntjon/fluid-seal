"""Tests for `fluid_seal.capsule` (Same-Bytes CAS, TOCTOU, Probation, Instant LKG Rollback)."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent
if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and (PKG_DIR / "src").is_dir():
    sys.path.insert(0, str(PKG_DIR / "src"))

from fluid_seal.capsule import CapsuleHost, StaleEpochError  # noqa: E402

PY_GOOD = PKG_DIR / "examples" / "reference_worker.py"
PY_BAD = PKG_DIR / "examples" / "broken_fm007_worker.py"
JS_GOOD = PKG_DIR / "examples" / "reference_worker.mjs"
NODE_EXE = shutil.which("node")


class CapsuleHostPublicTests(unittest.TestCase):
    def test_same_bytes_rejects_broken_and_promotes_node_after_probation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
            try:
                py_cap = host.ingest_capsule(PY_GOOD, "python")
                reg = host.register_slot("sim", py_cap, verify=True)
                self.assertTrue(reg["registered"])
                host.step_slot("sim")

                bad_cap = host.ingest_capsule(PY_BAD, "python")
                rej = host.admit_and_hotswap("sim", bad_cap, probation_ticks=3)
                self.assertFalse(rej["swapped"])
                self.assertIn("FM-007", rej["gate"]["missing_seals"])

                host.kill_worker("sim")
                deg = host.step_slot("sim")
                self.assertEqual(deg["status"], "DEGRADED")
                self.assertTrue(deg["lights_on"])

                target_p = JS_GOOD if NODE_EXE else PY_GOOD
                target_rt = "javascript" if NODE_EXE else "python"
                cand = host.ingest_capsule(target_p, target_rt)
                swap = host.admit_and_hotswap("sim", cand, probation_ticks=3)
                self.assertTrue(swap["swapped"])
                self.assertEqual(swap["status"], "PROBATION")
                for _ in range(2):
                    self.assertEqual(host.step_slot("sim")["status"], "PROBATION")
                prom = host.step_slot("sim")
                self.assertTrue(prom["promoted_lkg"])
                self.assertEqual(host.slots["sim"].lkg_cap.sha256, cand.sha256)
                self.assertEqual(host.slots["sim"].genesis_lkg_cap.sha256, py_cap.sha256)
            finally:
                host.close()

    def test_toctou_isolation_cas_tamper_and_probation_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            staging = td_p / "staging.py"
            shutil.copyfile(PY_GOOD, staging)
            host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
            try:
                cap = host.ingest_capsule(staging, "python")
                staging.write_text("raise RuntimeError('mutated')\n", encoding="utf-8")
                self.assertTrue(host.register_slot("sim", cap, verify=False)["registered"])

                # CAS disk tamper check
                os.chmod(cap.cas_path, stat.S_IWRITE | stat.S_IREAD)
                orig = cap.cas_path.read_bytes()
                cap.cas_path.write_text("# tampered\n", encoding="utf-8")
                self.assertEqual(host.admit_and_hotswap("sim", cap)["verdict"], "CAS_TAMPER_DETECTED")
                cap.cas_path.write_bytes(orig)
                os.chmod(cap.cas_path, stat.S_IREAD)

                # Mid-probation kill triggers instant 1-tick rollback + SHA quarantine
                target_p = JS_GOOD if NODE_EXE else PY_GOOD
                target_rt = "javascript" if NODE_EXE else "python"
                cand = host.ingest_capsule(target_p, target_rt)
                self.assertTrue(host.admit_and_hotswap("sim", cand, probation_ticks=4)["swapped"])
                host.kill_worker("sim")
                rb = host.step_slot("sim")
                self.assertTrue(rb["rolled_back"])
                self.assertEqual(rb["status"], "HEALTHY")
                self.assertEqual(rb["sha256"], cap.sha256)
                self.assertEqual(host.admit_and_hotswap("sim", cand)["verdict"], "QUARANTINED_CAPSULE")
            finally:
                host.close()

    def test_monotonic_epoch_fence_refuses_stale_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
            try:
                cap = host.ingest_capsule(PY_GOOD, "python")
                self.assertTrue(host.register_slot("sim", cap, verify=False)["registered"])
                ep1 = host.slots["sim"].epoch
                self.assertEqual(ep1, 1)

                # Valid epoch commit succeeds
                v_ok = host.commit_external_state("sim", expected_epoch=ep1, sim_tick=1, summary={"tick": 1, "actors": []})
                self.assertGreaterEqual(v_ok, 2)

                # Advance epoch via rollback
                rb = host.rollback_lkg("sim", reason="epoch_fence_test")
                ep2 = rb["new_epoch"]
                self.assertEqual(ep2, 2)

                # Stale epoch commit & step MUST raise StaleEpochError and NOT mutate state
                with self.assertRaises(StaleEpochError):
                    host.commit_external_state("sim", expected_epoch=ep1, sim_tick=99, summary={"tick": 99})
                with self.assertRaises(StaleEpochError):
                    host.step_slot("sim", ticks=1, expected_epoch=ep1)

                self.assertEqual(host.slots["sim"].late_mutations_refused, 2)
                summary, tick, ver = host.read_state("sim")
                self.assertEqual(tick, 1)
                self.assertEqual(ver, v_ok)
                self.assertEqual(summary.get("tick"), 1)

                # Current epoch step succeeds cleanly
                ok_step = host.step_slot("sim", ticks=1, expected_epoch=ep2)
                self.assertEqual(ok_step["epoch"], ep2)
                self.assertTrue(ok_step["lights_on"])

                # Verify audit trail recorded both refusals
                rows = host.conn.execute(
                    "SELECT COUNT(*) FROM event_log WHERE slot = 'sim' AND kind = 'late_mutation_refused'"
                ).fetchone()
                self.assertEqual(rows[0], 2)
            finally:
                host.close()


if __name__ == "__main__":
    unittest.main()
