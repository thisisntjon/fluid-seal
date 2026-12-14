"""Tests for fluid-seal v0.3.0 examples: spatial-drift-demo & hearsay-determinism-wrapper."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PKG_DIR / "src"
NODE_EXE = shutil.which("node")

SPATIAL_DEMO = PKG_DIR / "examples" / "spatial-drift-demo" / "run_demo.py"
SPATIAL_ADAPTER = PKG_DIR / "examples" / "spatial-drift-demo" / "seal_adapter.py"
HEARSAY_ADAPTER = PKG_DIR / "examples" / "hearsay-determinism-wrapper" / "hearsay_seal_adapter.py"
HEARSAY_STUB = PKG_DIR / "examples" / "hearsay-determinism-wrapper" / "sample_stub_sim.mjs"
HEARSAY_RECEIPT = PKG_DIR / "examples" / "hearsay-determinism-wrapper" / "HEARSAY_DETERMINISM_RECEIPT.json"


def _sub_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
        env["PYTHONPATH"] = str(SRC_DIR)
    else:
        env.pop("PYTHONPATH", None)
    return env


class V030ExamplesTests(unittest.TestCase):
    def test_spatial_drift_demo_one_command_passes(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SPATIAL_DEMO), "--json"],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=90,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["envelope_schema"], "ssr-receipt-envelope/v1")
        self.assertEqual(data["verdict"], "PASS")
        m = data["metrics"]
        self.assertTrue(m["stage1_unit_tests_green_on_buggy_code"])
        self.assertTrue(m["stage2_caught_clone_drift_fm002"])
        self.assertTrue(m["stage2_caught_unwired_spatial_fm006"])
        self.assertTrue(m["stage2_caught_monotonic_epoch_break"])
        self.assertTrue(m["stage3_fixed_seal_pass"])
        self.assertEqual(m["stage3_fixed_knockouts_killed"], "3/3")
        self.assertTrue(m["stage3_fixed_epoch_fence_pass"])

    def test_spatial_drift_adapter_rejects_forged_oracle_pin(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "fluid_seal",
                "hook",
                "--adapter",
                f'"{sys.executable}" "{SPATIAL_ADAPTER}" --bug none',
                "--cards",
                "FM-001",
                "FM-002",
                "FM-006",
                "--pin-oracle",
                "0000000000000000",
            ],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "ORACLE_TAMPER_DETECTED")

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_hearsay_wrapper_offline_stub_passes_and_kills_knockouts(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(HEARSAY_ADAPTER),
                "--sim-module",
                str(HEARSAY_STUB),
                "--seeds",
                "1,2,42",
                "--subject-name",
                "sample_stub_sim.mjs",
                "--subject-rev",
                "v0.3.0",
                "--verify",
            ],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rep = json.loads(proc.stdout)
        self.assertEqual(rep["envelope_schema"], "ssr-receipt-envelope/v1")
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["knockouts_killed"], "3/3")
        self.assertEqual(rep["seeds_tested"], 3)
        self.assertEqual(rep["distinct_seed_digests"], 3)
        self.assertEqual(rep["epistemic_leaks"], 0)
        self.assertRegex(rep["verified_date"], r"^\d{4}-\d{2}-\d{2}$")

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_hearsay_wrapper_catches_nondeterminism_and_epistemic_leak(self) -> None:
        broken_js = """
const IDS = ['a', 'b', 'c'];
let calls = 0;
export const C = { ids: () => [...IDS] };
export class Game {
  constructor(seed) {
    calls += 1;
    this.day = 0;
    this.world = {
      seed_value: seed,
      witch: 'a',
      nights_done: 1,
      weather: ['clear'],
      events: [{ id: calls, kind: 'weather' }], // nondeterministic across replays
      hexes: [{ victim: 'b', slot: 0, seen_by: [] }],
      lies: [],
      threats: [],
    };
    this.reveal = null;
  }
  can_ask() { return true; }
  ask() {}
  end_day() { this.day += 1; this.world.nights_done += 1; }
  accuse(id) { this.reveal = { share: `${calls}:${id}` }; }
}
export const Speech = {
  answer(_w, id, _qt, night) {
    return { lines: [{ text: 'leak', claims: [{ who: id, night, valid: false }] }] };
  },
};
export const Verifier = {
  check(_w, _id, claim) { return Boolean(claim.valid); },
};
"""
        with tempfile.TemporaryDirectory() as td:
            bad_sim = Path(td) / "broken_sim.mjs"
            bad_sim.write_text(broken_js, encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(HEARSAY_ADAPTER),
                    "--sim-module",
                    str(bad_sim),
                    "--seeds",
                    "1,2",
                    "--verify",
                ],
                capture_output=True,
                text=True,
                env=_sub_env(),
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            rep = json.loads(proc.stdout)
            self.assertEqual(rep["verdict"], "FAIL")
            self.assertGreater(rep["epistemic_leaks"], 0)

    def test_hearsay_receipt_integrity_and_no_local_path_leaks(self) -> None:
        self.assertTrue(HEARSAY_RECEIPT.is_file())
        raw = HEARSAY_RECEIPT.read_text(encoding="utf-8")
        rep = json.loads(raw)
        self.assertEqual(rep["envelope_schema"], "ssr-receipt-envelope/v1")
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["seeds_tested"], 24)
        self.assertEqual(rep["claims_verified"], 2727)
        self.assertEqual(rep["epistemic_leaks"], 0)
        self.assertEqual(rep["knockouts_killed"], "3/3")
        self.assertEqual(len(rep["target_sim_sha256"]), 64)
        self.assertEqual(len(rep["combined_replay_sha256"]), 64)
        self.assertRegex(rep["verified_date"], r"^\d{4}-\d{2}-\d{2}$")

        # Verify pinned oracle matches live installed/source fluid_seal oracle
        h_proc = subprocess.run(
            [sys.executable, "-m", "fluid_seal", "oracle-hash"],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=30,
            check=True,
        )
        self.assertEqual(rep["oracle_sha256"], h_proc.stdout.strip())

        # Zero local paths or host identifiers in receipt
        self.assertIsNone(re.search(r"[A-Za-z]:\\", raw), "Windows drive path leaked in receipt")
        for forbidden in ("/Users/", "/home/", "AppData", "Desktop"):
            self.assertNotIn(forbidden.lower(), raw.lower())


if __name__ == "__main__":
    unittest.main()
