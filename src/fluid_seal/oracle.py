"""Language-agnostic 3-legged behavioral trace oracle (FM-001..FM-007).

Zero external dependencies (Python 3.11+ stdlib only). Evaluates `fluid-trace/v1`
JSON traces emitted by any runtime (Python, Node.js/TypeScript, GDScript, Rust, Go)
or synthesized externally by `fluid_seal.blackbox`:
  - Leg 1 (Always): invariant holds on every recorded step/event.
  - Leg 2 (Sometimes): hazard/boundary witness actually fired (blocks vacuous runs).
  - Leg 3 (Knockout): surgical fault flips PASS -> FAIL (catches test theater).
"""
from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

ORACLE_PATH = Path(__file__).resolve()


def oracle_sha256() -> str:
    """Return full 64-char SHA-256 of this oracle module for tamper pinning."""
    return hashlib.sha256(ORACLE_PATH.read_bytes()).hexdigest()


@dataclass
class CardResult:
    card_id: str
    always_ok: bool
    sometimes_ok: bool
    passed: bool
    always_failures: list[str]
    witnesses: dict[str, bool]


def _events(trace: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [ev for ev in trace.get("events", []) if ev.get("kind") == kind]


def check_fm001(trace: dict[str, Any]) -> CardResult:
    """FM-001: Non-vacuous execution (no green tests on an inert simulation)."""
    ticks = int(trace.get("ticks_executed", 0))
    events = trace.get("events", [])
    delta_events = [ev for ev in events if ev.get("state_delta") is True]

    failures: list[str] = []
    if ticks <= 0:
        failures.append(f"ticks_executed={ticks} (simulation never stepped)")
    if not trace.get("final_state_hash"):
        failures.append("missing final_state_hash")

    witnesses = {
        "ticks_ran": ticks > 0,
        "real_state_delta_occurred": len(delta_events) > 0,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-001", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm002(trace: dict[str, Any]) -> CardResult:
    """FM-002: Save/resume determinism equivalence across checkpoints."""
    checks = trace.get("save_resume_checks", [])
    failures: list[str] = []
    prng_advanced = False

    for idx, item in enumerate(checks):
        cont = item.get("continuous_hash")
        resumed = item.get("resumed_hash")
        tick = item.get("tick")
        steps_after = int(item.get("prng_steps_after_reload", 0))
        if steps_after > 0:
            prng_advanced = True
        if not cont or not resumed:
            failures.append(f"checkpoint[{idx}] tick={tick} missing hash")
        elif cont != resumed:
            failures.append(f"save/resume drift at tick={tick}: continuous={cont} != resumed={resumed}")

    witnesses = {
        "at_least_one_checkpoint_tested": len(checks) > 0,
        "prng_advanced_after_reload": prng_advanced,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-002", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm003(trace: dict[str, Any]) -> CardResult:
    """FM-003: Single canonical read model & pure stat recomputation."""
    failures: list[str] = []
    resolutions = _events(trace, "conflict_resolution")
    for idx, ev in enumerate(resolutions):
        if bool(ev.get("resolved")) and bool(ev.get("query_view_active")):
            failures.append(
                f"split read-model drift on conflict_resolution[{idx}] (tick {ev.get('tick')}): "
                f"conflict '{ev.get('conflict_id')}' resolved=True but query_view_active=True"
            )

    roundtrips = _events(trace, "stat_roundtrip")
    clamped_exercised = False
    for idx, ev in enumerate(roundtrips):
        base = float(ev.get("base_value", 0.0))
        peak = float(ev.get("clamped_peak", 0.0))
        after = float(ev.get("after_remove", 0.0))
        if abs(peak - base) > 1e-6:
            clamped_exercised = True
        if abs(after - base) > 1e-6:
            failures.append(
                f"clamped delta stat drift on stat_roundtrip[{idx}] (tick {ev.get('tick')}): "
                f"base={base} != after_remove={after}"
            )

    witnesses = {
        "conflict_resolution_exercised": len(resolutions) > 0,
        "clamped_stat_roundtrip_exercised": clamped_exercised,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-003", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm004(trace: dict[str, Any]) -> CardResult:
    """FM-004: Epistemic isolation (no omniscient truth leaks to non-witnesses)."""
    secrets = _events(trace, "secret_action")
    failures: list[str] = []
    saw_unwitnessed = False
    saw_witnessed = False

    for idx, ev in enumerate(secrets):
        actor = ev.get("actor")
        witnesses_set = set(ev.get("witnesses", []))
        deltas = ev.get("belief_deltas", {})
        if not witnesses_set:
            saw_unwitnessed = True
        else:
            saw_witnessed = True

        for npc_id, delta in deltas.items():
            if delta == 0:
                continue
            if npc_id == actor:
                continue
            if npc_id not in witnesses_set:
                failures.append(
                    f"omniscient leak on secret_action[{idx}] (tick {ev.get('tick')}): "
                    f"non-witness '{npc_id}' changed belief by {delta} (witnesses={sorted(witnesses_set)})"
                )

    witnesses = {
        "unwitnessed_secret_action_exercised": saw_unwitnessed,
        "witnessed_secret_action_exercised": saw_witnessed,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-004", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm005(trace: dict[str, Any]) -> CardResult:
    """FM-005: Exclusive atomic TTL leases (zero dual-grants, zero leaked leases)."""
    failures: list[str] = []
    active: dict[str, tuple[str, int]] = {}
    saw_contention_reject = False
    saw_expiry_or_revoke = False

    for ev in trace.get("events", []):
        kind = ev.get("kind")
        tick = int(ev.get("tick", 0))
        res = ev.get("resource")
        actor = ev.get("actor")

        for r in [k for k, (_, exp) in active.items() if tick >= exp]:
            del active[r]

        if kind == "lease_acquire":
            ttl = int(ev.get("ttl", 0))
            granted = bool(ev.get("granted", False))
            if granted and ttl <= 0:
                failures.append(f"tick {tick}: lease on '{res}' granted with non-finite ttl={ttl}")
            if granted:
                if res in active and active[res][0] != actor:
                    failures.append(
                        f"tick {tick}: dual exclusive lease on '{res}': held by '{active[res][0]}' "
                        f"(until {active[res][1]}), also granted to '{actor}'"
                    )
                else:
                    active[str(res)] = (str(actor), tick + max(ttl, 1))
            else:
                if res in active:
                    saw_contention_reject = True
        elif kind in ("lease_expire", "lease_revoke", "lease_release"):
            saw_expiry_or_revoke = True
            if res in active:
                del active[str(res)]

    end_leases = int(trace.get("end_active_leases", len(active)))
    if end_leases > 0:
        failures.append(f"leaked leases at end of run: end_active_leases={end_leases}")

    witnesses = {
        "contention_rejection_exercised": saw_contention_reject,
        "ttl_expiry_or_revoke_exercised": saw_expiry_or_revoke,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-005", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm006(trace: dict[str, Any]) -> CardResult:
    """FM-006: Wired spatial index & deterministic work-counter gate."""
    wc = trace.get("work_counters")
    failures: list[str] = []
    if not isinstance(wc, dict) or not wc:
        return CardResult(
            "FM-006",
            always_ok=True,
            sometimes_ok=False,
            passed=False,
            always_failures=[],
            witnesses={"work_counters_recorded": False, "nontrivial_actor_count": False},
        )

    actors = int(wc.get("actors", 0))
    los_checks = float(wc.get("los_checks_per_tick", 0.0))
    baseline_max = float(wc.get("baseline_max_los_checks", 0.0))
    spatial_hits = int(wc.get("spatial_index_hits", 0))

    if actors >= 10 and spatial_hits <= 0:
        failures.append(
            f"unwired spatial index: actors={actors} but spatial_index_hits={spatial_hits} (all-pairs scan)"
        )
    if baseline_max > 0 and los_checks > baseline_max * 1.25:
        failures.append(
            f"work counter budget exceeded: los_checks_per_tick={los_checks} > 1.25x baseline ({baseline_max * 1.25:.1f})"
        )

    witnesses = {
        "work_counters_recorded": True,
        "nontrivial_actor_count": actors >= 10,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-006", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


def check_fm007(trace: dict[str, Any]) -> CardResult:
    """FM-007: Conservation/idempotency, hard cascade cap, and habituation dampening."""
    failures: list[str] = []

    seen_clues: dict[tuple[str, str], int] = {}
    saw_dup_clue = False
    for idx, ev in enumerate(_events(trace, "clue_pickup")):
        key = (str(ev.get("actor")), str(ev.get("clue_id")))
        count_after = int(ev.get("clue_count_after", 0))
        if key in seen_clues:
            saw_dup_clue = True
            if count_after > seen_clues[key]:
                failures.append(
                    f"repeatable clue exploit on clue_pickup[{idx}]: {key} rose from {seen_clues[key]} to {count_after}"
                )
        else:
            seen_clues[key] = count_after

    cascades = _events(trace, "reaction_cascade")
    saw_cascade = False
    for idx, ev in enumerate(cascades):
        max_d = int(ev.get("max_allowed_depth", 8))
        obs_d = int(ev.get("observed_depth", 0))
        term = bool(ev.get("terminated", False))
        if obs_d > max_d or not term:
            failures.append(
                f"reaction_cascade[{idx}] exceeded cap: observed={obs_d}, max={max_d}, terminated={term}"
            )
        elif obs_d == max_d and term:
            saw_cascade = True

    last_delta: dict[tuple[str, str], float] = {}
    saw_repeat_stim = False
    for idx, ev in enumerate(_events(trace, "social_stimulus")):
        key = (str(ev.get("actor")), str(ev.get("stimulus")))
        delta = float(ev.get("delta", 0.0))
        if key in last_delta:
            saw_repeat_stim = True
            if delta >= last_delta[key]:
                failures.append(
                    f"habituation missing on social_stimulus[{idx}] for {key}: delta {delta} >= previous {last_delta[key]}"
                )
        last_delta[key] = delta

    witnesses = {
        "duplicate_clue_pickup_exercised": saw_dup_clue,
        "cascade_cap_exercised": saw_cascade,
        "repeated_stimulus_exercised": saw_repeat_stim,
    }
    always_ok = not failures
    sometimes_ok = all(witnesses.values())
    return CardResult("FM-007", always_ok, sometimes_ok, always_ok and sometimes_ok, failures, witnesses)


ORACLES: dict[str, Callable[[dict[str, Any]], CardResult]] = {
    "FM-001": check_fm001,
    "FM-002": check_fm002,
    "FM-003": check_fm003,
    "FM-004": check_fm004,
    "FM-005": check_fm005,
    "FM-006": check_fm006,
    "FM-007": check_fm007,
}

DEFAULT_KNOCKOUT_MUTANTS: dict[str, str] = {
    "FM-001": "fm001_inert_loop",
    "FM-002": "fm002_drop_prng_on_save",
    "FM-003": "fm003_split_read_model_drift",
    "FM-004": "fm004_omniscient_leak",
    "FM-005": "fm005_drop_lease_exclusivity",
    "FM-006": "fm006_unwired_spatial_hash",
    "FM-007": "fm007_repeatable_clue_exploit",
}


def evaluate_trace(trace: dict[str, Any], card_ids: list[str]) -> list[CardResult]:
    if trace.get("schema") != "fluid-trace/v1":
        raise ValueError(f"unsupported trace schema {trace.get('schema')!r}; expected 'fluid-trace/v1'")
    results: list[CardResult] = []
    for cid in card_ids:
        if cid not in ORACLES:
            raise KeyError(f"no oracle registered for card {cid!r}")
        results.append(ORACLES[cid](trace))
    return results


def _split_cmd(cmd: str) -> list[str]:
    raw = shlex.split(cmd, posix=False)
    return [a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in ('"', "'") else a for a in raw]


def run_adapter(adapter_cmd: str, mutant: str | None = None, timeout_s: float = 30.0) -> tuple[dict[str, Any], str]:
    argv = _split_cmd(adapter_cmd) + ["--emit-trace"]
    if mutant:
        argv += ["--mutant", mutant]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"adapter timed out after {timeout_s}s: {adapter_cmd!r}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"adapter failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
    raw = proc.stdout
    return json.loads(raw), hashlib.sha256(raw.encode("utf-8")).hexdigest()


def run_knockout_suite(
    adapter_cmd: str,
    card_ids: list[str],
    mutants: dict[str, str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    mutant_map = mutants if mutants is not None else DEFAULT_KNOCKOUT_MUTANTS
    baseline_trace, baseline_sha = run_adapter(adapter_cmd, mutant=None, timeout_s=timeout_s)
    baseline_results = evaluate_trace(baseline_trace, card_ids)
    baseline_ok = all(r.passed for r in baseline_results)

    knockouts: list[dict[str, Any]] = []
    all_killed = True
    for cid in card_ids:
        mut = mutant_map.get(cid)
        if not mut:
            all_killed = False
            knockouts.append({"card_id": cid, "mutant": None, "killed": False, "error": "missing_mutant_for_card"})
            continue
        m_trace, m_sha = run_adapter(adapter_cmd, mutant=mut, timeout_s=timeout_s)
        m_res = evaluate_trace(m_trace, [cid])[0]
        killed = not m_res.passed
        if not killed:
            all_killed = False
        knockouts.append({
            "card_id": cid,
            "mutant": mut,
            "killed": killed,
            "mutant_trace_sha256": m_sha[:16],
            "always_failures": m_res.always_failures,
            "witnesses": m_res.witnesses,
        })

    if not baseline_ok:
        verdict = "FAIL"
    elif not all_killed:
        verdict = "TEST_THEATER_DETECTED"
    else:
        verdict = "PASS"

    return {
        "schema": "fluid-receipt/v1",
        "verdict": verdict,
        "oracle_sha256": oracle_sha256(),
        "target": baseline_trace.get("target"),
        "language": baseline_trace.get("language"),
        "seed": baseline_trace.get("seed"),
        "baseline_trace_sha256": baseline_sha[:16],
        "cards_checked": card_ids,
        "baseline": [asdict(r) for r in baseline_results],
        "knockouts": knockouts,
        "knockouts_killed": f"{sum(1 for k in knockouts if k['killed'])}/{len(knockouts)}",
    }
