"""Regression and hardening tests for fluid-seal v0.3.1."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PKG_DIR / "src"
if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))

from fluid_seal import __version__, blackbox, diff_oracle, hook, oracle  # noqa: E402
from fluid_seal.capsule import CapsuleHost  # noqa: E402

PY_EMITTER = PKG_DIR / "examples" / "python_emitter.py"
PY_REF_WORKER = PKG_DIR / "examples" / "reference_worker.py"
PY_BROKEN_WORKER = PKG_DIR / "examples" / "broken_fm007_worker.py"
EXPECTED_ORACLE_SHA = "231402fe73319e73447a9ebb195acc5c981b5eb97d1f7db350a299dae22c941d"


def _run_cli(
    *args: str,
    stdin_text: str | None = None,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if not env.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
        env["PYTHONPATH"] = str(SRC_DIR)
    else:
        env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-m", "fluid_seal", *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(cwd) if cwd is not None else None,
        check=False,
        timeout=90,
    )


class V031HardeningTests(unittest.TestCase):
    def test_version_and_oracle_pin_preserved(self) -> None:
        self.assertEqual(__version__, "0.3.1")
        self.assertEqual(oracle.oracle_sha256(), EXPECTED_ORACLE_SHA)
        ver = _run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        self.assertIn("0.3.1", ver.stdout)

    def test_empty_seeds_and_empty_cards_fail_closed_config_error(self) -> None:
        # 1. hook --blackbox-cmd with --seeds "" MUST fail closed with rc=2 (never vacuous PASS)
        r_hook = _run_cli(
            "hook",
            "--blackbox-cmd",
            "nonexistent_worker_binary_xyz",
            "--lang",
            "python",
            "--seeds",
            "",
            "--pin-oracle",
            EXPECTED_ORACLE_SHA[:16],
        )
        self.assertEqual(r_hook.returncode, 2, r_hook.stdout + r_hook.stderr)
        data_hook = json.loads(r_hook.stdout)
        self.assertEqual(data_hook["verdict"], "CONFIG_ERROR")
        self.assertIn("seeds", data_hook["error"].lower())

        # 2. blackbox --seeds "" MUST fail closed with rc=2
        r_bb = _run_cli(
            "blackbox",
            "--cmd",
            "nonexistent_worker_binary_xyz",
            "--lang",
            "python",
            "--seeds",
            "",
        )
        self.assertEqual(r_bb.returncode, 2, r_bb.stdout + r_bb.stderr)
        self.assertEqual(json.loads(r_bb.stdout)["verdict"], "CONFIG_ERROR")

        # 3. Empty cards list in Python API MUST fail closed with rc=2
        rc, rep = hook.run_pinned_hook(
            cards=[],
            adapter_cmd=f'"{sys.executable}" "{PY_EMITTER}"',
        )
        self.assertEqual(rc, 2)
        self.assertEqual(rep["verdict"], "CONFIG_ERROR")

    def test_tcb_hash_pinning_and_capsule_receipt_fields(self) -> None:
        h = _run_cli("tcb-hash")
        self.assertEqual(h.returncode, 0, h.stderr)
        tcb_sha = h.stdout.strip()
        self.assertEqual(len(tcb_sha), 64)
        self.assertEqual(tcb_sha, hook.tcb_sha256())

        # Valid --pin-tcb passes
        ok = _run_cli(
            "hook",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--cards",
            "FM-001",
            "--pin-tcb",
            tcb_sha,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        ok_data = json.loads(ok.stdout)
        self.assertEqual(ok_data["verdict"], "PASS")
        self.assertEqual(ok_data["tcb_sha256"], tcb_sha)

        # Forged --pin-tcb MUST fail closed with rc=2
        bad = _run_cli(
            "hook",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--pin-tcb",
            "0000000000000000",
        )
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stdout)["verdict"], "TCB_TAMPER_DETECTED")

        # CapsuleHost admission gate receipt records both oracle_sha256 and tcb_sha256
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
            try:
                cap = host.ingest_capsule(PY_REF_WORKER, "python")
                reg = host.register_slot("slot0", cap, verify=False, seed=42)
                self.assertTrue(reg["registered"])
                swap = host.admit_and_hotswap("slot0", cap, probation_ticks=5, seed=42)
                self.assertTrue(swap["swapped"])
                self.assertEqual(swap["gate"]["oracle_sha256"], EXPECTED_ORACLE_SHA)
                self.assertEqual(swap["gate"]["tcb_sha256"], tcb_sha)
            finally:
                host.close()

        # Unpinned hook (neither --pin-oracle nor --pin-tcb) fails closed with rc=2
        unpinned = _run_cli(
            "hook",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--cards",
            "FM-001",
        )
        self.assertEqual(unpinned.returncode, 2)
        self.assertEqual(json.loads(unpinned.stdout)["verdict"], "CONFIG_ERROR")

    def test_claude_stop_and_cursor_stop_protocols(self) -> None:
        tcb_sha = hook.tcb_sha256()

        # 1. claude-stop PASS -> rc=0
        ok = _run_cli(
            "hook",
            "--protocol",
            "claude-stop",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--cards",
            "FM-001",
            "--pin-tcb",
            tcb_sha,
            stdin_text=json.dumps({"stop_hook_active": False}),
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(json.loads(ok.stdout)["verdict"], "PASS")

        # 2. claude-stop FAIL -> rc=2 + JSON {"decision": "block"} + non-empty stderr
        fail = _run_cli(
            "hook",
            "--protocol",
            "claude-stop",
            "--blackbox-cmd",
            f'"{sys.executable}" -I "{PY_BROKEN_WORKER}" --serve',
            "--lang",
            "python",
            "--seeds",
            "42",
            "--pin-tcb",
            tcb_sha,
            stdin_text=json.dumps({"stop_hook_active": False}),
        )
        self.assertEqual(fail.returncode, 2, fail.stdout + fail.stderr)
        fail_json = json.loads(fail.stdout)
        self.assertEqual(fail_json["decision"], "block")
        self.assertIn("FM-007", fail_json["reason"])
        self.assertTrue(fail.stderr.strip())

        # 3. claude-stop infinite-loop guard -> stop_hook_active: true returns rc=0 without rerunning failing cmd
        guarded = _run_cli(
            "hook",
            "--protocol",
            "claude-stop",
            "--blackbox-cmd",
            "nonexistent_worker_binary_xyz",
            "--lang",
            "python",
            "--pin-tcb",
            tcb_sha,
            stdin_text=json.dumps({"stop_hook_active": True}),
        )
        self.assertEqual(guarded.returncode, 0, guarded.stdout + guarded.stderr)
        self.assertTrue(json.loads(guarded.stdout)["continue"])

        # 4. cursor-stop FAIL -> rc=0 with followup_message; loop_count >= max -> empty rc=0
        cur_fail = _run_cli(
            "hook",
            "--protocol",
            "cursor-stop",
            "--blackbox-cmd",
            f'"{sys.executable}" -I "{PY_BROKEN_WORKER}" --serve',
            "--lang",
            "python",
            "--seeds",
            "42",
            "--pin-tcb",
            tcb_sha,
            stdin_text=json.dumps({"loop_count": 0}),
        )
        self.assertEqual(cur_fail.returncode, 0)
        self.assertIn("followup_message", json.loads(cur_fail.stdout))

        cur_guard = _run_cli(
            "hook",
            "--protocol",
            "cursor-stop",
            "--blackbox-cmd",
            "nonexistent_worker_binary_xyz",
            "--lang",
            "python",
            "--pin-tcb",
            tcb_sha,
            "--max-stop-loops",
            "2",
            stdin_text=json.dumps({"loop_count": 2}),
        )
        self.assertEqual(cur_guard.returncode, 0)
        self.assertEqual(cur_guard.stdout.strip(), "")

    def test_builtin_demo_runs_from_empty_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as empty_dir:
            res = _run_cli("demo", "--json", cwd=empty_dir)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["verdict"], "PASS")
            m = data["metrics"]
            self.assertEqual(m["oracle_sha256"], EXPECTED_ORACLE_SHA)
            self.assertEqual(m["tcb_sha256"], hook.tcb_sha256())
            self.assertTrue(m["stage1_unit_tests_green_on_buggy_code"])
            self.assertTrue(m["stage2_caught_clone_drift_fm002"])
            self.assertTrue(m["stage2_caught_unwired_spatial_fm006"])
            self.assertTrue(m["stage2_caught_monotonic_epoch_break"])
            self.assertTrue(m["stage3_fixed_seal_pass"])
            self.assertEqual(m["stage3_fixed_knockouts_killed"], "3/3")
            self.assertTrue(m["stage3_fixed_epoch_fence_pass"])

        # Module form used by hooks/hooks.json also works
        env = dict(os.environ)
        if not env.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
            env["PYTHONPATH"] = str(SRC_DIR)
        else:
            env.pop("PYTHONPATH", None)
        mod = subprocess.run(
            [sys.executable, "-m", "fluid_seal._demo.seal_adapter", "--bug", "none", "--emit-trace"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
        self.assertEqual(mod.returncode, 0, mod.stdout + mod.stderr)
        self.assertEqual(json.loads(mod.stdout)["schema"], "fluid-trace/v1")

    def test_blackbox_stderr_surfacing_and_clean_json_fail(self) -> None:
        # Worker that writes an explicit diagnostic to stderr and exits 1
        cmd = f'"{sys.executable}" -c "import sys; sys.stderr.write(\'BOOM_STDERR_MARKER\\n\'); sys.exit(1)"'
        res = _run_cli("blackbox", "--cmd", cmd, "--lang", "python", "--seeds", "42")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["verdict"], "FAIL")
        self.assertIn("BOOM_STDERR_MARKER", data["error"])
        self.assertEqual(res.stderr.strip(), "")

        # hook also catches crashing worker cleanly into JSON FAIL without traceback
        h_res = _run_cli(
            "hook",
            "--blackbox-cmd",
            cmd,
            "--lang",
            "python",
            "--seeds",
            "42",
            "--pin-tcb",
            hook.tcb_sha256(),
        )
        self.assertEqual(h_res.returncode, 1, h_res.stdout + h_res.stderr)
        h_data = json.loads(h_res.stdout)
        self.assertEqual(h_data["verdict"], "FAIL")
        self.assertIn("BOOM_STDERR_MARKER", h_data["error"])

    def test_blackbox_checkpoint3_snapshot_failure_not_masked_by_checkpoint11(self) -> None:
        # Worker returns ok=False on the first snapshot call (cp=3) and ok=True on later calls (cp=11)
        worker_code = (
            "import json, sys\n"
            "snaps = 0\n"
            "tick = 0\n"
            "for line in sys.stdin:\n"
            "    if not line.strip(): continue\n"
            "    req = json.loads(line)\n"
            "    op = req.get('op')\n"
            "    if op == 'init':\n"
            "        tick = 0\n"
            "        print(json.dumps({'ok': True}), flush=True)\n"
            "    elif op == 'step':\n"
            "        tick += int(req.get('ticks', 1))\n"
            "        print(json.dumps({'ok': True, 'tick': tick, 'state_hash': f'h{tick}', 'actors': []}), flush=True)\n"
            "    elif op == 'snapshot':\n"
            "        snaps += 1\n"
            "        ok = snaps > 1\n"
            "        print(json.dumps({'ok': ok, 'state': {'tick': tick}}), flush=True)\n"
            "    elif op == 'restore':\n"
            "        print(json.dumps({'ok': True}), flush=True)\n"
            "    else:\n"
            "        print(json.dumps({'ok': True}), flush=True)\n"
        )
        with tempfile.TemporaryDirectory() as td:
            wp = Path(td) / "cp3_fail_worker.py"
            wp.write_text(worker_code, encoding="utf-8")
            rep = blackbox.probe_worker(
                f'"{sys.executable}" -I "{wp}"',
                "cp3-fail",
                "python",
                seed=42,
                card_ids=["FM-001", "FM-002"],
            )
            self.assertFalse(rep["g0_checks"]["snapshot"])

    def test_diff_oracle_mixed_list_and_shadow_error_isolation(self) -> None:
        mixed = [1.0] * 20 + ["non_numeric_item"] + [2.0] * 120
        summary = diff_oracle.summarize_large_output(mixed)
        self.assertIsInstance(summary, list)
        self.assertEqual(len(summary), 141)
        self.assertEqual(summary[20], "non_numeric_item")

        pure = [float(i) for i in range(150)]
        pure_summary = diff_oracle.summarize_large_output(pure)
        self.assertIn("$float_buffer", pure_summary)
        self.assertEqual(pure_summary["$float_buffer"]["len"], 150)

        def good(x: int) -> int:
            return x + 1

        def crashing(_x: int) -> int:
            raise RuntimeError("accelerated boom")

        env_key = "FLUID_STRANGLER_TEST_V031_MODE"
        old_val = os.environ.get(env_key)
        os.environ[env_key] = "shadow"
        try:
            router = diff_oracle.StranglerRouter(
                name="v031-shadow-test",
                original=good,
                accelerated=crashing,
                env_var=env_key,
            )
            out = router(41)
            self.assertEqual(out, 42)
            self.assertEqual(router.shadow_errors, 1)
            self.assertEqual(router.stats()["shadow_errors"], 1)
        finally:
            if old_val is None:
                os.environ.pop(env_key, None)
            else:
                os.environ[env_key] = old_val

    def test_release_workflow_and_claude_plugin_manifests(self) -> None:
        wf = (PKG_DIR / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
        self.assertNotIn("workflow_dispatch", wf)
        self.assertIn("persist-credentials: false", wf)
        self.assertIn('Path.cwd() / "src"', wf)
        self.assertGreaterEqual(wf.count("!github.event.release.draft"), 2)
        self.assertGreaterEqual(wf.count("!github.event.release.prerelease"), 2)
        self.assertIn('"merge-base", "--is-ancestor"', wf)

        plugin = json.loads((PKG_DIR / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["version"], __version__)
        mkt = json.loads((PKG_DIR / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(mkt["plugins"][0]["version"], __version__)
        hooks_cfg = json.loads((PKG_DIR / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        cmd = hooks_cfg["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("--protocol claude-stop", cmd)
        self.assertIn(EXPECTED_ORACLE_SHA, cmd)
        self.assertIn(hook.tcb_sha256(), cmd)


if __name__ == "__main__":
    unittest.main()
