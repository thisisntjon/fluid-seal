"""Standalone verification suite for the zero-dependency `fluid-seal` package."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PKG_DIR / "src"
REPO_ROOT = PKG_DIR.parent.parent
NODE_EXE = shutil.which("node")

PY_EMITTER = PKG_DIR / "examples" / "python_emitter.py"
JS_EMITTER = PKG_DIR / "examples" / "node_emitter.mjs"
PY_REF_WORKER = PKG_DIR / "examples" / "reference_worker.py"
PY_BROKEN_WORKER = PKG_DIR / "examples" / "broken_fm007_worker.py"
JS_REF_WORKER = PKG_DIR / "examples" / "reference_worker.mjs"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if not env.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
        env["PYTHONPATH"] = str(SRC_DIR)
    else:
        env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, "-m", "fluid_seal", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )


class FluidSealCliTests(unittest.TestCase):
    def test_oracle_hash_and_tamper_pinning(self) -> None:
        h = _run_cli("oracle-hash")
        self.assertEqual(h.returncode, 0, h.stderr)
        sha = h.stdout.strip()
        self.assertEqual(len(sha), 64)

        # Valid pin passes with 7/7 knockouts killed
        ok = _run_cli(
            "hook",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--knockout",
            "--pin-oracle",
            sha[:16],
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        data = json.loads(ok.stdout)
        self.assertEqual(data["verdict"], "PASS")
        self.assertEqual(data["result"]["knockouts_killed"], "7/7")

        # Tampered / mismatched pin MUST fail with exit code 2
        bad = _run_cli(
            "hook",
            "--adapter",
            f'"{sys.executable}" "{PY_EMITTER}"',
            "--pin-oracle",
            "0000000000000000",
        )
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stdout)["verdict"], "ORACLE_TAMPER_DETECTED")

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_node_emitter_knockouts(self) -> None:
        res = _run_cli("check", "--adapter", f'"{NODE_EXE}" "{JS_EMITTER}"', "--knockout")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        rep = json.loads(res.stdout)
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["knockouts_killed"], "7/7")

    def test_init_recipes_stamps_exact_oracle_pin(self) -> None:
        sha16 = _run_cli("oracle-hash").stdout.strip()[:16]
        with tempfile.TemporaryDirectory() as td:
            res = _run_cli("init-recipes", "--dir", td)
            self.assertEqual(res.returncode, 0, res.stderr)
            td_p = Path(td)
            for fname in ("pre-commit-config.yaml", "github-action.yml", "ide-stop-hook.json", "SKILL.md"):
                content = (td_p / fname).read_text(encoding="utf-8")
                self.assertIn(sha16, content, f"{fname} missing pinned oracle hash {sha16}")
            stop_cfg = json.loads((td_p / "ide-stop-hook.json").read_text(encoding="utf-8"))
            self.assertIn("Stop", stop_cfg["hooks"])

    def test_blackbox_cli_passes_repaired_and_rejects_broken(self) -> None:
        sha16 = _run_cli("oracle-hash").stdout.strip()[:16]
        with tempfile.TemporaryDirectory() as td:
            receipt = Path(td) / "receipt.json"
            ok = _run_cli(
                "hook",
                "--blackbox-cmd",
                f'"{sys.executable}" -I "{PY_REF_WORKER}" --serve',
                "--lang",
                "python",
                "--seeds",
                "17,42",
                "--pin-oracle",
                sha16,
                "--receipt",
                str(receipt),
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertTrue(receipt.is_file())
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["verdict"], "PASS")

            fail = _run_cli(
                "blackbox",
                "--cmd",
                f'"{sys.executable}" -I "{PY_BROKEN_WORKER}" --serve',
                "--lang",
                "python",
                "--seeds",
                "42",
            )
            self.assertEqual(fail.returncode, 1)
            fail_rep = json.loads(fail.stdout)
            self.assertEqual(fail_rep["verdict"], "FAIL")
            self.assertEqual(fail_rep["seed_reports"][0]["failed_cards"][0]["card_id"], "FM-007")

    @unittest.skipUnless(NODE_EXE is not None, "node executable not on PATH")
    def test_blackbox_cli_passes_node_permission_worker(self) -> None:
        ok = _run_cli(
            "blackbox",
            "--cmd",
            f'"{NODE_EXE}" --permission "{JS_REF_WORKER}" --serve',
            "--lang",
            "javascript",
            "--seeds",
            "42",
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(json.loads(ok.stdout)["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
