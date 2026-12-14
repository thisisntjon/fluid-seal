"""One-command runnable showcase: `python examples/spatial-drift-demo/run_demo.py`.

Demonstrates in a single deterministic run (zero dependencies, Python 3.11+ stdlib):
  Stage 1: Standard unit tests pass 100% GREEN even with all 3 regressions planted.
  Stage 2: Tamper-pinned `fluid-seal` deterministically catches all 3 regressions:
           (a) Clone drift (`FM-002`)
           (b) Unwired spatial index (`FM-006`)
           (c) Monotonic epoch break (`CapsuleHost` epoch fence)
  Stage 3: Once fixed, `fluid-seal` passes with 3/3 knockouts killed AND the
           monotonic epoch fence refuses stale-epoch mutations without corruption.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEMO_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEMO_DIR.parent.parent
SRC_DIR = REPO_ROOT / "src"

if str(DEMO_DIR) not in sys.path:
    sys.path.insert(0, str(DEMO_DIR))
if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))

from drone_sim import commit_snapshot_to_host  # noqa: E402
from fluid_seal import oracle  # noqa: E402
from fluid_seal.capsule import CapsuleHost, StaleEpochError  # noqa: E402
from fluid_seal.diff_oracle import build_ssr_envelope, safe_subprocess_env  # noqa: E402


def _cli_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = safe_subprocess_env(extra)
    if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
        env["PYTHONPATH"] = str(SRC_DIR)
    else:
        env.pop("PYTHONPATH", None)
    if os.environ.get("FLUID_SEAL_TEST_INSTALLED"):
        env["FLUID_SEAL_TEST_INSTALLED"] = os.environ["FLUID_SEAL_TEST_INSTALLED"]
    return env


def _run_fluid_seal_hook(bug: str, pin_oracle: str, knockout: bool = False) -> tuple[int, dict[str, Any]]:
    adapter = DEMO_DIR / "seal_adapter.py"
    adapter_cmd = f'"{sys.executable}" "{adapter}" --bug {bug}'
    cmd = [
        sys.executable,
        "-m",
        "fluid_seal",
        "hook",
        "--adapter",
        adapter_cmd,
        "--cards",
        "FM-001",
        "FM-002",
        "FM-006",
        "--pin-oracle",
        pin_oracle,
    ]
    if knockout:
        cmd.append("--knockout")
    proc = subprocess.run(cmd, capture_output=True, text=True, env=_cli_env(), timeout=60, check=False)
    payload = json.loads(proc.stdout) if proc.stdout.strip() else {"stderr": proc.stderr.strip()}
    return proc.returncode, payload


MINIMAL_CAPSULE_PY = (
    "import json, sys\n"
    "for line in sys.stdin:\n"
    "    if not line.strip(): continue\n"
    "    req = json.loads(line)\n"
    "    op = req.get('op')\n"
    "    if op == 'init':\n"
    "        print(json.dumps({'ok': True}), flush=True)\n"
    "    elif op == 'step':\n"
    "        print(json.dumps({'ok': True, 'tick': req.get('ticks', 1), 'actors': []}), flush=True)\n"
    "    else:\n"
    "        print(json.dumps({'ok': True}), flush=True)\n"
)


def _verify_epoch_fence(*, bug_epoch_fence: bool) -> dict[str, Any]:
    """Verify monotonic epoch fencing across rollback (epoch 1 -> epoch 2)."""
    with tempfile.TemporaryDirectory(prefix="spatial-drift-epoch-") as td:
        td_p = Path(td)
        worker_path = td_p / "minimal_capsule.py"
        worker_path.write_text(MINIMAL_CAPSULE_PY, encoding="utf-8")
        host = CapsuleHost(td_p / "host.sqlite3", td_p / "cas")
        try:
            cap = host.ingest_capsule(worker_path, "python")
            host.register_slot("warehouse", cap, verify=False)
            ep1 = host.slots["warehouse"].epoch
            commit_snapshot_to_host(
                host,
                "warehouse",
                expected_epoch=ep1,
                sim_tick=1,
                summary={"tick": 1, "phase": "healthy"},
                bug_epoch_fence=bug_epoch_fence,
            )
            rb = host.rollback_lkg("warehouse", reason="demo_failover")
            ep2 = rb["new_epoch"]

            # Late stale-epoch worker attempts to commit tick 99 under old epoch 1
            stale_refused = False
            try:
                commit_snapshot_to_host(
                    host,
                    "warehouse",
                    expected_epoch=ep1,
                    sim_tick=99,
                    summary={"tick": 99, "phase": "stale_corrupt"},
                    bug_epoch_fence=bug_epoch_fence,
                )
            except StaleEpochError:
                stale_refused = True

            # Also test stale-epoch step refusal on CapsuleHost
            step_refused = False
            try:
                host.step_slot("warehouse", ticks=1, expected_epoch=ep1)
            except StaleEpochError:
                step_refused = True

            summary, tick_after, _ = host.read_state("warehouse")
            state_intact = tick_after == 1 and summary.get("phase") == "healthy"
            current_epoch_ok = host.step_slot("warehouse", ticks=1, expected_epoch=ep2)["epoch"] == ep2

            passed = stale_refused and step_refused and state_intact and current_epoch_ok
            return {
                "verdict": "PASS" if passed else "FAIL",
                "bug_epoch_fence": bug_epoch_fence,
                "old_epoch": ep1,
                "new_epoch": ep2,
                "stale_commit_refused": stale_refused,
                "stale_step_refused": step_refused,
                "state_intact": state_intact,
                "observed_tick_after_stale_write": tick_after,
                "late_mutations_refused": host.slots["warehouse"].late_mutations_refused,
            }
        finally:
            host.close()


def run_demo() -> dict[str, Any]:
    pin = oracle.oracle_sha256()

    # Stage 1: Standard unit tests with ALL THREE regressions active -> 100% GREEN
    unit_env = _cli_env(
        {
            "DEMO_BUG_CLONE_DRIFT": "1",
            "DEMO_BUG_UNWIRED_SPATIAL": "1",
            "DEMO_BUG_EPOCH_FENCE": "1",
        }
    )
    unit_proc = subprocess.run(
        [sys.executable, str(DEMO_DIR / "test_unit_suite.py"), "-v"],
        capture_output=True,
        text=True,
        env=unit_env,
        timeout=60,
        check=False,
    )
    unit_passed_despite_bugs = unit_proc.returncode == 0

    # Stage 2: Tamper-pinned fluid-seal catches ALL THREE regressions deterministically
    rc_clone, rep_clone = _run_fluid_seal_hook("clone_drift", pin, knockout=False)
    caught_clone = rc_clone == 1 and "FM-002" in rep_clone.get("result", {}).get("failed_cards", [])

    rc_spatial, rep_spatial = _run_fluid_seal_hook("unwired_spatial", pin, knockout=False)
    caught_spatial = rc_spatial == 1 and "FM-006" in rep_spatial.get("result", {}).get("failed_cards", [])

    rep_epoch_bug = _verify_epoch_fence(bug_epoch_fence=True)
    caught_epoch = rep_epoch_bug["verdict"] == "FAIL" and not rep_epoch_bug["state_intact"]

    # Stage 3: Fixed code PASSES tamper-pinned fluid-seal (3/3 knockouts) + epoch fence
    rc_fixed, rep_fixed = _run_fluid_seal_hook("none", pin, knockout=True)
    fixed_seal_pass = (
        rc_fixed == 0
        and rep_fixed.get("verdict") == "PASS"
        and rep_fixed.get("result", {}).get("knockouts_killed") == "3/3"
    )

    rep_epoch_fixed = _verify_epoch_fence(bug_epoch_fence=False)
    fixed_epoch_pass = (
        rep_epoch_fixed["verdict"] == "PASS"
        and rep_epoch_fixed["late_mutations_refused"] == 2
        and rep_epoch_fixed["state_intact"]
    )

    overall_ok = (
        unit_passed_despite_bugs
        and caught_clone
        and caught_spatial
        and caught_epoch
        and fixed_seal_pass
        and fixed_epoch_pass
    )

    return build_ssr_envelope(
        tool="fluid-seal",
        oracle_sha256=pin,
        subject_name="examples/spatial-drift-demo",
        subject_rev="v0.3.0",
        verdict="PASS" if overall_ok else "FAIL",
        extra={
            "metrics": {
                "oracle_sha256": pin,
                "stage1_unit_tests_green_on_buggy_code": unit_passed_despite_bugs,
                "stage2_caught_clone_drift_fm002": caught_clone,
                "stage2_caught_unwired_spatial_fm006": caught_spatial,
                "stage2_caught_monotonic_epoch_break": caught_epoch,
                "stage3_fixed_seal_pass": fixed_seal_pass,
                "stage3_fixed_knockouts_killed": rep_fixed.get("result", {}).get("knockouts_killed"),
                "stage3_fixed_epoch_fence_pass": fixed_epoch_pass,
            },
            "receipts": {
                "stage2_clone_drift": rep_clone,
                "stage2_unwired_spatial": rep_spatial,
                "stage2_epoch_break": rep_epoch_bug,
                "stage3_fixed_hook": rep_fixed,
                "stage3_fixed_epoch": rep_epoch_fixed,
            },
        },
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the one-command fluid-seal spatial-drift demo")
    ap.add_argument("--json", action="store_true", help="Print full JSON receipt only")
    ap.add_argument("--receipt", default=None, help="Optional path to save JSON receipt")
    args = ap.parse_args(argv)

    result = run_demo()
    if args.receipt:
        rp = Path(args.receipt)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        m = result["metrics"]
        print("=== fluid-seal spatial-drift-demo ===")
        print(f"Oracle SHA-256: {m['oracle_sha256'][:16]}...")
        print(f"[Stage 1] Standard unit tests on buggy code (3 bugs planted): {'PASS (100% GREEN - missed all 3!)' if m['stage1_unit_tests_green_on_buggy_code'] else 'FAIL'}")
        print(f"[Stage 2a] fluid-seal catches clone drift (FM-002):           {'CAUGHT (FAIL rc=1)' if m['stage2_caught_clone_drift_fm002'] else 'MISSED'}")
        print(f"[Stage 2b] fluid-seal catches unwired spatial index (FM-006): {'CAUGHT (FAIL rc=1)' if m['stage2_caught_unwired_spatial_fm006'] else 'MISSED'}")
        print(f"[Stage 2c] Epoch fence catches monotonic epoch break:         {'CAUGHT (corrupt tick 99 detected)' if m['stage2_caught_monotonic_epoch_break'] else 'MISSED'}")
        print(f"[Stage 3a] Fixed sim passes fluid-seal hook + knockouts:      {'PASS (' + str(m['stage3_fixed_knockouts_killed']) + ' knockouts killed)' if m['stage3_fixed_seal_pass'] else 'FAIL'}")
        print(f"[Stage 3b] Fixed commit path enforces monotonic epoch fence:  {'PASS (StaleEpochError refused 2/2)' if m['stage3_fixed_epoch_fence_pass'] else 'FAIL'}")
        print(f"OVERALL VERDICT: {result['verdict']}")

    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
