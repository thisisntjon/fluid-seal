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
        self.assertEqual(rep["save_reload_exact_matches"], 3)
        self.assertEqual(rep["fresh_replay_exact_matches"], 3)
        self.assertGreater(rep["checkpoint_bytes_total"], 0)
        self.assertGreater(rep["observed_prng_steps_after_reload"], 0)
        self.assertEqual(rep["distinct_seed_digests"], 3)
        self.assertEqual(rep["epistemic_leaks"], 0)
        self.assertGreater(rep["direct_witness_ledger_hits"], 0)
        self.assertEqual(rep["gate_failures"], [])
        self.assertRegex(rep["verified_date"], r"^\d{4}-\d{2}-\d{2}$")

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_f1_hearsay_save_reload_checkpoint_and_prng_drop_knockout(self) -> None:
        """F1: FM-002 exercises real JSON checkpoint save/reload + observed post-reload PRNG steps."""
        clean = subprocess.run(
            [
                sys.executable,
                str(HEARSAY_ADAPTER),
                "--sim-module",
                str(HEARSAY_STUB),
                "--seeds",
                "1,2,42",
                "--emit-trace",
            ],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=60,
            check=True,
        )
        clean_trace = json.loads(clean.stdout)
        self.assertEqual(clean_trace["meta"]["save_reload_exact_matches"], 3)
        self.assertEqual(clean_trace["meta"]["observed_prng_steps_after_reload"], 24)
        for item in clean_trace["save_resume_checks"]:
            self.assertEqual(item["continuous_hash"], item["resumed_hash"])
            self.assertGreater(item["prng_steps_after_reload"], 0)

        # Dropping PRNG state during JSON restore MUST diverge post-reload continuation
        mut = subprocess.run(
            [
                sys.executable,
                str(HEARSAY_ADAPTER),
                "--sim-module",
                str(HEARSAY_STUB),
                "--seeds",
                "1,2,42",
                "--emit-trace",
                "--mutant",
                "fm002_drop_prng_on_save",
            ],
            capture_output=True,
            text=True,
            env=_sub_env(),
            timeout=60,
            check=True,
        )
        mut_trace = json.loads(mut.stdout)
        first_cp = mut_trace["save_resume_checks"][0]
        self.assertNotEqual(first_cp["continuous_hash"], first_cp["resumed_hash"])
        self.assertGreater(first_cp["prng_steps_after_reload"], 0)

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_f2_hearsay_actor_only_verifier_failure_fails_closed(self) -> None:
        """F2: Even a Verifier.check() failure limited solely to the actor MUST fail both PASS and FM-004."""
        actor_leak_js = """
const IDS = ['alice', 'bram', 'cora', 'dax'];
export const C = { ids: () => [...IDS] };
export class Rng {
  constructor(seed = 1) { this.state = seed >>> 0; }
  next_u32() { this.state = (this.state + 0x6d2b79f5) >>> 0; return this.state; }
  below(n) { return n <= 0 ? 0 : this.next_u32() % n; }
}
export class World {
  constructor(seed) {
    this.seed_value = seed;
    this._plan_rng = new Rng(seed ^ 1);
    this._witch_rng = new Rng(seed ^ 2);
    this._director_rng = new Rng(seed ^ 3);
    this._sight_rng = new Rng(seed ^ 4);
    this.witch = 'alice';
    this.nights_done = 1;
    this.weather = ['clear'];
    this.events = [{ id: 1, night: 0, kind: 'weather' }];
    this.hexes = [{ victim: 'bram', slot: 0, seen_by: [] }];
    this.ledgers = { alice: [], bram: [], cora: [], dax: [] };
    this.lies = [];
    this.threats = [];
  }
}
export class Game {
  constructor(seed) {
    this.world = new World(seed);
    this.day = 0;
    this.phase = 'day';
    this.questions_left = 5;
    this.transcript = [];
    this.notebook = [];
    this.leaks = 0;
    this.accused = '';
    this.reveal = {};
    this._told_today = [];
    this._asked = new Map();
  }
  can_ask() { return true; }
  ask(id, qt, arg) { this._asked.set(`${id}|${qt}|${arg}`, true); }
  end_day() {
    this.day += 1;
    const night = this.world.nights_done;
    this.world.nights_done += 1;
    const slot = this.world._witch_rng.below(4);
    this.world.hexes.push({ victim: 'cora', slot, seen_by: ['bram'] });
    this.world.ledgers.bram.push({
      kind: 'saw_pass', subject: 'alice', night, slot, hops: 0
    });
    this.world.events.push({ id: this.world.events.length + 1, night, kind: 'hex', slot });
  }
  accuse(id) { this.reveal = { share: `${this.world.seed_value}:${id}` }; }
}
export const Speech = {
  answer(world, id, _qt, night) {
    // ONLY the witch actor emits an unverified claim; all non-witnesses and witnesses stay clean
    if (id === world.witch && night === 0) {
      return { lines: [{ text: 'actor_bad_claim', claims: [{ who: id, night, valid: false }] }] };
    }
    return { lines: [{ text: 'clean', claims: [{ who: id, night, valid: true }] }] };
  },
};
export const Verifier = {
  check(_world, _id, claim) { return Boolean(claim.valid); },
};
"""
        with tempfile.TemporaryDirectory() as td:
            bad_sim = Path(td) / "actor_leak_sim.mjs"
            bad_sim.write_text(actor_leak_js, encoding="utf-8")

            # 1. Adapter --verify MUST fail closed with epistemic_leaks_nonzero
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
            self.assertTrue(
                any(f.startswith("epistemic_leaks_nonzero:") for f in rep["gate_failures"]),
                f"Expected epistemic_leaks_nonzero in {rep['gate_failures']}",
            )

            # 2. Standalone fluid-seal hook on FM-004 MUST ALSO fail closed
            pin = subprocess.run(
                [sys.executable, "-m", "fluid_seal", "oracle-hash"],
                capture_output=True,
                text=True,
                env=_sub_env(),
                timeout=30,
                check=True,
            ).stdout.strip()
            hook_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "fluid_seal",
                    "hook",
                    "--adapter",
                    f'"{sys.executable}" "{HEARSAY_ADAPTER}" --sim-module "{bad_sim}" --seeds 1,2',
                    "--cards",
                    "FM-004",
                    "--pin-oracle",
                    pin,
                ],
                capture_output=True,
                text=True,
                env=_sub_env(),
                timeout=60,
                check=False,
            )
            self.assertEqual(hook_proc.returncode, 1)
            hook_rep = json.loads(hook_proc.stdout)
            self.assertEqual(hook_rep["verdict"], "FAIL")
            self.assertIn("FM-004", hook_rep["result"]["failed_cards"])

    def test_hearsay_receipt_integrity_and_no_local_path_leaks(self) -> None:
        self.assertTrue(HEARSAY_RECEIPT.is_file())
        raw = HEARSAY_RECEIPT.read_text(encoding="utf-8")
        rep = json.loads(raw)
        self.assertEqual(rep["envelope_schema"], "ssr-receipt-envelope/v1")
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["seeds_tested"], 24)
        self.assertEqual(rep["save_reload_exact_matches"], 24)
        self.assertEqual(rep["fresh_replay_exact_matches"], 24)
        self.assertGreater(rep["checkpoint_bytes_total"], 0)
        self.assertGreater(rep["observed_prng_steps_after_reload"], 0)
        self.assertEqual(rep["claims_verified"], 2727)
        self.assertEqual(rep["epistemic_leaks"], 0)
        self.assertGreater(rep["direct_witness_ledger_hits"], 0)
        self.assertEqual(rep["knockouts_killed"], "3/3")
        self.assertEqual(rep["gate_failures"], [])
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
