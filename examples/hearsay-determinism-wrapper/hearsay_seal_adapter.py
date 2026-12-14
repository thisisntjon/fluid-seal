"""Read-only `fluid-seal` save/reload determinism & epistemic wrapper for Hearsay (`sim.mjs`).

Demonstrates multi-consumer portability of `fluid-seal` on a second open SSR
simulation without modifying or vendoring the target simulation:
  - Runs the supplied Hearsay ES module (`--sim-module`) out-of-process in Node.js
    under `fluid_seal.diff_oracle.safe_subprocess_env()`.
  - Emits an authentic `fluid-trace/v1` trace covering:
      * FM-001: Non-vacuous multi-day execution across all parity seeds.
      * FM-002: Genuine mid-game JSON checkpoint serialize -> restore -> continue
                round-trip (Day 0 -> Day 1 checkpoint -> Day 2 + accuse) with
                actual instrumented `Rng.next_u32()` post-reload step counts, plus
                an independent fresh-run replay cross-check across 24 edge seeds.
      * FM-004: Direct observed belief checks from `world.ledgers` (`hops === 0`)
                plus fail-closed `Verifier.check()` enforcement across every
                villager (including actor and witness speakers).
  - Supports `--knockout` mutants (`fm001_inert_loop`, `fm002_drop_prng_on_save`,
    `fm004_omniscient_leak`) and emits a dates-only `ssr-receipt-envelope/v1` receipt.

Python 3.11+ standard library + local Node.js built-ins only.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

WRAPPER_DIR = Path(__file__).resolve().parent
REPO_ROOT = WRAPPER_DIR.parent.parent
SRC_DIR = REPO_ROOT / "src"
if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and SRC_DIR.is_dir():
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))

from fluid_seal import hook, oracle  # noqa: E402
from fluid_seal.diff_oracle import build_ssr_envelope, safe_subprocess_env  # noqa: E402

PARITY_SEEDS: tuple[int, ...] = (
    0,
    1,
    2,
    3,
    5,
    7,
    13,
    42,
    77,
    101,
    4242,
    7932,
    8191,
    31337,
    65537,
    104729,
    999999,
    20261211,
    123456789,
    2147483647,
    4294967295,
    5000000000,
    -1,
    1013904223,
)

CARDS: list[str] = ["FM-001", "FM-002", "FM-004"]


def run_probe(sim_module: Path, seeds: list[int], mutant: str | None = None) -> dict[str, Any]:
    node_exe = shutil.which("node")
    if not node_exe:
        raise RuntimeError("node executable not found on PATH")
    runner = WRAPPER_DIR / "hearsay_probe_runner.mjs"
    payload = {
        "sim_path": str(sim_module.resolve()),
        "seeds": seeds,
        "mutant": mutant,
    }
    proc = subprocess.run(
        [node_exe, str(runner)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=safe_subprocess_env(),
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"hearsay_probe_runner failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def verify_and_build_receipt(
    sim_module: Path,
    *,
    subject_name: str = "simoneresearch.com/sim/hearsay/sim.mjs",
    subject_rev: str | None = None,
    seeds: list[int] | None = None,
) -> tuple[int, dict[str, Any]]:
    seed_list = list(PARITY_SEEDS) if seeds is None else list(seeds)
    pin = oracle.oracle_sha256()
    baseline_trace = run_probe(sim_module, seed_list, mutant=None)
    meta = baseline_trace.get("meta", {})
    sim_sha = str(meta.get("sim_sha256", ""))
    eff_rev = subject_rev if subject_rev else (f"sha256:{sim_sha[:16]}" if sim_sha else "public-live")

    seeds_csv = ",".join(str(s) for s in seed_list)
    adapter_cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --sim-module "{sim_module.resolve()}" --seeds {seeds_csv}'
    rc, hook_report = hook.run_pinned_hook(
        pin_oracle=pin,
        cards=CARDS,
        adapter_cmd=adapter_cmd,
        knockout=True,
    )

    # Explicit fail-closed gates covering both oracle hook AND observed target invariants (F1 + F2)
    gate_failures: list[str] = []
    if rc != 0 or hook_report.get("verdict") != "PASS":
        gate_failures.append(f"fluid_seal_hook_failed:{hook_report.get('verdict')}")
    if int(meta.get("epistemic_leaks", -1)) != 0:
        gate_failures.append(f"epistemic_leaks_nonzero:{meta.get('epistemic_leaks')}")
    if int(meta.get("claims_verified", 0)) <= 0:
        gate_failures.append("no_claims_verified")
    if int(meta.get("save_reload_exact_matches", 0)) != len(seed_list):
        gate_failures.append(
            f"save_reload_mismatch:{meta.get('save_reload_exact_matches')}/{len(seed_list)}"
        )
    if int(meta.get("fresh_replay_exact_matches", 0)) != len(seed_list):
        gate_failures.append(
            f"fresh_replay_mismatch:{meta.get('fresh_replay_exact_matches')}/{len(seed_list)}"
        )
    if int(meta.get("observed_prng_steps_after_reload", 0)) <= 0:
        gate_failures.append("no_observed_prng_steps_after_reload")
    if int(meta.get("distinct_seed_digests", 0)) < min(2, len(seed_list)):
        gate_failures.append("insufficient_distinct_seed_digests")

    passed = len(gate_failures) == 0

    envelope = build_ssr_envelope(
        tool="fluid-seal",
        oracle_sha256=pin,
        subject_name=subject_name,
        subject_rev=eff_rev,
        verdict="PASS" if passed else "FAIL",
        extra={
            "target_sim_sha256": meta.get("sim_sha256"),
            "cards_checked": CARDS,
            "seeds_tested": meta.get("seeds_tested"),
            "distinct_seed_digests": meta.get("distinct_seed_digests"),
            "save_reload_exact_matches": meta.get("save_reload_exact_matches"),
            "fresh_replay_exact_matches": meta.get("fresh_replay_exact_matches"),
            "checkpoint_bytes_total": meta.get("checkpoint_bytes_total"),
            "observed_prng_steps_after_reload": meta.get("observed_prng_steps_after_reload"),
            "combined_replay_sha256": meta.get("combined_replay_sha256"),
            "claims_verified": meta.get("claims_verified"),
            "epistemic_leaks": meta.get("epistemic_leaks"),
            "direct_witness_ledger_hits": meta.get("direct_witness_ledger_hits"),
            "unwitnessed_hexes": meta.get("unwitnessed_hexes"),
            "witnessed_hexes": meta.get("witnessed_hexes"),
            "knockouts_killed": hook_report.get("result", {}).get("knockouts_killed"),
            "baseline_trace_sha256": hook_report.get("result", {}).get("baseline_trace_sha256"),
            "gate_failures": gate_failures,
            "sample_seed_digests": {
                str(k): meta.get("per_seed_digests", {}).get(str(k))
                for k in seed_list[:5]
            },
        },
    )
    return (0 if passed else 1), envelope


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only fluid-seal wrapper for Hearsay sim.mjs")
    ap.add_argument("--sim-module", required=True, help="Path to read-only Hearsay sim.mjs")
    ap.add_argument("--seeds", default=",".join(str(s) for s in PARITY_SEEDS), help="Comma-separated integer seeds")
    ap.add_argument("--emit-trace", action="store_true", help="Emit fluid-trace/v1 JSON to stdout")
    ap.add_argument(
        "--mutant",
        choices=["fm001_inert_loop", "fm002_drop_prng_on_save", "fm004_omniscient_leak"],
        default=None,
    )
    ap.add_argument("--verify", action="store_true", help="Run pinned fluid-seal hook + knockouts and emit envelope receipt")
    ap.add_argument("--subject-name", default="simoneresearch.com/sim/hearsay/sim.mjs")
    ap.add_argument("--subject-rev", default=None, help="Subject revision tag (defaults to sha256:<16> of sim-module)")
    ap.add_argument("--receipt", default=None, help="Optional output path for JSON receipt")
    args = ap.parse_args(argv)

    seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
    sim_path = Path(args.sim_module)

    if args.emit_trace:
        trace = run_probe(sim_path, seeds, mutant=args.mutant)
        print(json.dumps(trace))
        return 0

    if args.verify:
        rc, envelope = verify_and_build_receipt(
            sim_path,
            subject_name=args.subject_name,
            subject_rev=args.subject_rev,
            seeds=seeds,
        )
        if args.receipt:
            rp = Path(args.receipt)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(envelope, indent=2))
        return rc

    ap.error("specify either --emit-trace or --verify")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
