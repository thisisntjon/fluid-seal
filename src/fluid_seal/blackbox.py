"""External Black-Box Behavioral Probe Driver for `fluid-seal`.

Drives any standalone worker speaking the newline JSON-RPC protocol (`--serve`)
with ZERO self-reported traces, synthesizes host-observed `fluid-trace/v1` events
(including an empirical sub-quadratic scaling probe for FM-006), and scores them
via `fluid_seal.oracle`.
"""
from __future__ import annotations

import hashlib
import json
import queue
import shlex
import statistics
import subprocess
import threading
import time
from typing import Any

from fluid_seal import oracle


def _split_cmd(cmd: str) -> list[str]:
    raw = shlex.split(cmd, posix=False)
    return [a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in ('"', "'") else a for a in raw]


def _canon_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _exact_neighbor_pairs(actors: list[dict[str, Any]], radius: float) -> int:
    r2 = radius * radius + 1e-9
    count = 0
    n = len(actors)
    coords = [(float(a["x"]), float(a["y"])) for a in actors]
    for i in range(n):
        xi, yi = coords[i]
        for j in range(i + 1, n):
            dx = xi - coords[j][0]
            dy = yi - coords[j][1]
            if dx * dx + dy * dy <= r2:
                count += 1
    return count


class RpcClient:
    """Bounded-timeout newline JSON-RPC client for one `--serve` worker."""

    def __init__(self, cmd: str, timeout_s: float = 6.0) -> None:
        self.cmd = cmd
        self.timeout_s = timeout_s
        self.proc = subprocess.Popen(
            _split_cmd(cmd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def _readline(self, timeout_s: float) -> str:
        assert self.proc.stdout is not None
        out_q: queue.Queue[str | BaseException] = queue.Queue(maxsize=1)

        def _r() -> None:
            try:
                assert self.proc.stdout is not None
                out_q.put(self.proc.stdout.readline())
            except BaseException as exc:  # noqa: BLE001
                out_q.put(exc)

        threading.Thread(target=_r, daemon=True).start()
        try:
            item = out_q.get(timeout=timeout_s)
        except queue.Empty as exc:
            raise TimeoutError(f"RPC timed out after {timeout_s}s") from exc
        if isinstance(item, BaseException):
            raise item
        return item

    def call(self, payload: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        line = self._readline(timeout_s if timeout_s is not None else self.timeout_s).strip()
        if not line:
            err_tail = ""
            if self.proc.stderr is not None:
                try:
                    raw_err = self.proc.stderr.read(2048).strip()
                    if raw_err:
                        err_tail = f": {raw_err.splitlines()[-1]}"
                except OSError:
                    pass
            raise EOFError(f"worker exited without response{err_tail}")
        resp = json.loads(line)
        if not isinstance(resp, dict):
            raise ValueError(f"non-dict RPC response: {resp!r}")
        return resp

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def __enter__(self) -> "RpcClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def _normalize_summary(raw: dict[str, Any]) -> dict[str, Any]:
    actors = sorted(
        [
            {
                "id": str(a["id"]),
                "x": round(float(a["x"]), 4),
                "y": round(float(a["y"]), 4),
                "zone": str(a["zone"]),
                "primary": round(float(a.get("primary", 90.0)), 4),
            }
            for a in raw.get("actors", [])
        ],
        key=lambda item: item["id"],
    )
    return {
        "tick": int(raw.get("tick", 0)),
        "actors": actors,
        "active_incidents": sorted(str(x) for x in raw.get("active_incidents", [])),
        "active_leases": sorted(
            [
                (str(l.get("resource")), str(l.get("actor")), int(l.get("expires_at", 0)))
                for l in raw.get("active_leases", [])
            ]
        ),
    }


def probe_worker(
    cmd: str,
    target_name: str,
    lang: str,
    seed: int = 42,
    card_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run G0 functional checks + host-observed FM-001..FM-007 probes on one `--serve` worker."""
    selected = card_ids or sorted(oracle.ORACLES.keys())
    events: list[dict[str, Any]] = []
    g0_checks: dict[str, bool] = {}

    with RpcClient(cmd) as c_cont:
        r_init = c_cont.call({"op": "init", "seed": seed, "actor_count": 12})
        g0_checks["init"] = bool(r_init.get("ok"))
        s0 = _normalize_summary(c_cont.call({"op": "state_summary"}))
        r_step1 = c_cont.call({"op": "step", "ticks": 1})
        g0_checks["step_advances"] = bool(r_step1.get("ok")) and int(r_step1.get("tick", 0)) >= 1
        s1 = _normalize_summary(c_cont.call({"op": "state_summary"}))
        c_cont.call({"op": "step", "ticks": 19})
        s20 = _normalize_summary(c_cont.call({"op": "state_summary"}))
        cont_hash = _canon_hash(s20)
        moved = s0["actors"] != s1["actors"] or s1["actors"] != s20["actors"]
        events.append({"tick": 1, "kind": "action", "actor": "sim", "state_delta": moved})

    save_resume_checks: list[dict[str, Any]] = []
    g0_checks["snapshot"] = True
    g0_checks["restore"] = True
    for cp in (3, 11):
        with RpcClient(cmd) as c_a:
            c_a.call({"op": "init", "seed": seed, "actor_count": 12})
            c_a.call({"op": "step", "ticks": cp})
            snap_state = _normalize_summary(c_a.call({"op": "state_summary"}))
            snap_resp = c_a.call({"op": "snapshot"})
            blob = str(snap_resp.get("blob", ""))
            g0_checks["snapshot"] &= bool(snap_resp.get("ok")) and len(blob) > 2

        with RpcClient(cmd) as c_b:
            c_b.call({"op": "init", "seed": seed + 7777, "actor_count": 12})
            rest_resp = c_b.call({"op": "restore", "blob": blob})
            g0_checks["restore"] &= bool(rest_resp.get("ok"))
            c_b.call({"op": "step", "ticks": 20 - cp})
            resumed_state = _normalize_summary(c_b.call({"op": "state_summary"}))
            resumed_hash = _canon_hash(resumed_state)
            rng_advanced = resumed_state["actors"] != snap_state["actors"]
            save_resume_checks.append({
                "tick": cp,
                "continuous_hash": cont_hash,
                "resumed_hash": resumed_hash,
                "prng_steps_after_reload": (20 - cp) if rng_advanced else 0,
            })

    end_active_leases = 0
    with RpcClient(cmd) as c:
        c.call({"op": "init", "seed": seed, "actor_count": 12})
        c.call({"op": "step", "ticks": 2})

        c.call({"op": "open_incident", "id": "inc_alpha"})
        before_res = c.call({"op": "active_incidents"}).get("ids", [])
        g0_checks["incident_open"] = "inc_alpha" in before_res
        c.call({"op": "resolve_incident", "id": "inc_alpha"})
        after_res = c.call({"op": "active_incidents"}).get("ids", [])
        events.append({
            "tick": 3,
            "kind": "conflict_resolution",
            "conflict_id": "inc_alpha",
            "resolved": True,
            "query_view_active": "inc_alpha" in after_res,
            "state_delta": True,
        })

        base_v = float(c.call({"op": "get_stat", "actor": "a0", "stat": "primary"}).get("value", 90.0))
        peak_v = float(
            c.call({"op": "apply_mod", "actor": "a0", "stat": "primary", "mod_id": "boost_1", "delta": 25.0}).get("value", base_v)
        )
        g0_checks["mod_applied"] = peak_v > base_v and peak_v <= 100.0 + 1e-6
        after_v = float(
            c.call({"op": "remove_mod", "actor": "a0", "stat": "primary", "mod_id": "boost_1"}).get("value", 0.0)
        )
        events.append({
            "tick": 4,
            "kind": "stat_roundtrip",
            "actor": "a0",
            "stat": "primary",
            "base_value": base_v,
            "clamped_peak": peak_v,
            "after_remove": after_v,
            "state_delta": True,
        })

        summary = _normalize_summary(c.call({"op": "state_summary"}))
        zone_counts: dict[str, list[str]] = {}
        for a in summary["actors"]:
            zone_counts.setdefault(a["zone"], []).append(a["id"])
        beliefs_before: dict[str, float] = {}
        for a in summary["actors"]:
            aid = a["id"]
            b = c.call({"op": "get_beliefs", "actor": aid}).get("beliefs", {})
            beliefs_before[aid] = float(b.get("a0", 0.0))

        c.call({"op": "private_action", "actor": "a0", "zone": "z_isolated_vault", "kind": "tamper"})
        unwitnessed_deltas: dict[str, float] = {}
        for a in summary["actors"]:
            aid = a["id"]
            if aid == "a0":
                continue
            b_now = float(c.call({"op": "get_beliefs", "actor": aid}).get("beliefs", {}).get("a0", 0.0))
            if abs(b_now - beliefs_before[aid]) > 1e-9:
                unwitnessed_deltas[aid] = round(b_now - beliefs_before[aid], 4)
        events.append({
            "tick": 5,
            "kind": "secret_action",
            "actor": "a0",
            "witnesses": [],
            "belief_deltas": unwitnessed_deltas,
            "state_delta": True,
        })

        occ_zone = None
        expected_witnesses: list[str] = []
        for z, members in sorted(zone_counts.items()):
            others = [m for m in members if m != "a0"]
            if others:
                occ_zone = z
                expected_witnesses = others
                break
        if occ_zone is not None:
            b_pre = {
                m: float(c.call({"op": "get_beliefs", "actor": m}).get("beliefs", {}).get("a0", 0.0))
                for m in expected_witnesses
            }
            c.call({"op": "private_action", "actor": "a0", "zone": occ_zone, "kind": "tamper"})
            wit_deltas: dict[str, float] = {}
            for a in summary["actors"]:
                aid = a["id"]
                if aid == "a0":
                    continue
                b_now = float(c.call({"op": "get_beliefs", "actor": aid}).get("beliefs", {}).get("a0", 0.0))
                prev = b_pre.get(aid, beliefs_before[aid])
                if abs(b_now - prev) > 1e-9:
                    wit_deltas[aid] = round(b_now - prev, 4)
            events.append({
                "tick": 6,
                "kind": "secret_action",
                "actor": "a0",
                "witnesses": expected_witnesses,
                "belief_deltas": wit_deltas,
                "state_delta": len(wit_deltas) > 0,
            })

        r_l1 = c.call({"op": "request_lease", "actor": "a0", "resource": "slot_1", "ttl": 5})
        g1 = bool(r_l1.get("granted"))
        g0_checks["lease_grant"] = g1
        events.append({"tick": 7, "kind": "lease_acquire", "resource": "slot_1", "actor": "a0", "ttl": 5, "granted": g1, "state_delta": g1})
        c.call({"op": "step", "ticks": 1})
        r_l2 = c.call({"op": "request_lease", "actor": "a1", "resource": "slot_1", "ttl": 5})
        g2 = bool(r_l2.get("granted"))
        events.append({"tick": 8, "kind": "lease_acquire", "resource": "slot_1", "actor": "a1", "ttl": 5, "granted": g2, "state_delta": g2})
        c.call({"op": "step", "ticks": 8})
        leases_after = c.call({"op": "active_leases"}).get("leases", [])
        end_active_leases = len(leases_after)
        if end_active_leases == 0:
            events.append({"tick": 16, "kind": "lease_expire", "resource": "slot_1", "actor": "a0"})

        c1 = int(c.call({"op": "inspect_record", "actor": "a0", "record_id": "clue_x"}).get("count", 0))
        c2 = int(c.call({"op": "inspect_record", "actor": "a0", "record_id": "clue_x"}).get("count", 0))
        events.append({"tick": 17, "kind": "clue_pickup", "actor": "a0", "clue_id": "clue_x", "clue_count_after": c1, "state_delta": c1 > 0})
        events.append({"tick": 18, "kind": "clue_pickup", "actor": "a0", "clue_id": "clue_x", "clue_count_after": c2, "state_delta": c2 != c1})

        links = {f"n{i}": [f"n{(i + 1) % 16}"] for i in range(16)}
        try:
            r_chain = c.call({"op": "trigger_chain", "start_node": "n0", "links": links}, timeout_s=3.0)
            hops = int(r_chain.get("hops", 99))
            term = bool(r_chain.get("terminated", False))
        except (TimeoutError, EOFError):
            hops = 99
            term = False
        events.append({
            "tick": 19,
            "kind": "reaction_cascade",
            "max_allowed_depth": 8,
            "observed_depth": hops,
            "terminated": term,
            "state_delta": True,
        })

        d1 = float(c.call({"op": "send_signal", "actor": "a0", "kind": "routine_ping"}).get("delta", 0.0))
        d2 = float(c.call({"op": "send_signal", "actor": "a0", "kind": "routine_ping"}).get("delta", 0.0))
        d3 = float(c.call({"op": "send_signal", "actor": "a0", "kind": "routine_ping"}).get("delta", 0.0))
        events.append({"tick": 19, "kind": "social_stimulus", "actor": "a0", "stimulus": "routine_ping", "delta": d1, "state_delta": True})
        events.append({"tick": 20, "kind": "social_stimulus", "actor": "a0", "stimulus": "routine_ping", "delta": d2, "state_delta": True})
        events.append({"tick": 20, "kind": "social_stimulus", "actor": "a0", "stimulus": "routine_ping", "delta": d3, "state_delta": True})

    radius = 12.0
    rounds = 150 if lang == "javascript" else 20
    scaling_ok = False
    scaling_ratio = 999.0
    pairs_exact_ok = False
    try:
        with RpcClient(cmd, timeout_s=12.0) as c_small:
            c_small.call({"op": "init", "seed": seed, "actor_count": 30})
            c_small.call({"op": "step", "ticks": 2})
            sum_s = _normalize_summary(c_small.call({"op": "state_summary"}))
            exp_s = _exact_neighbor_pairs(sum_s["actors"], radius) * rounds
            c_small.call({"op": "bench_nearby", "rounds": rounds, "radius": radius})
            t_small_samples = []
            for _ in range(3):
                t0 = time.perf_counter()
                resp_s = c_small.call({"op": "bench_nearby", "rounds": rounds, "radius": radius})
                t_small_samples.append((time.perf_counter() - t0) * 1000.0)
            got_s = int(resp_s.get("pairs_found", -1))

        with RpcClient(cmd, timeout_s=12.0) as c_big:
            c_big.call({"op": "init", "seed": seed, "actor_count": 300})
            c_big.call({"op": "step", "ticks": 2})
            sum_b = _normalize_summary(c_big.call({"op": "state_summary"}))
            exp_b = _exact_neighbor_pairs(sum_b["actors"], radius) * rounds
            c_big.call({"op": "bench_nearby", "rounds": rounds, "radius": radius})
            t_big_samples = []
            for _ in range(3):
                t0 = time.perf_counter()
                resp_b = c_big.call({"op": "bench_nearby", "rounds": rounds, "radius": radius})
                t_big_samples.append((time.perf_counter() - t0) * 1000.0)
            got_b = int(resp_b.get("pairs_found", -1))

        t_small = statistics.median(t_small_samples)
        t_big = statistics.median(t_big_samples)
        pairs_exact_ok = got_s == exp_s and got_b == exp_b
        scaling_ratio = t_big / max(t_small, 0.25)
        scaling_ok = pairs_exact_ok and (scaling_ratio < 38.0)
    except Exception:  # noqa: BLE001
        scaling_ok = False

    work_counters = {
        "actors": 300 if pairs_exact_ok else 12,
        "los_checks_per_tick": round(scaling_ratio * 2.0, 2) if scaling_ok else round(max(scaling_ratio * 3.0, 180.0), 2),
        "baseline_max_los_checks": 100,
        "spatial_index_hits": 300 if scaling_ok else 0,
    }

    trace = {
        "schema": "fluid-trace/v1",
        "target": target_name,
        "language": lang,
        "seed": seed,
        "ticks_executed": 20 if moved else 0,
        "final_state_hash": cont_hash,
        "save_resume_checks": save_resume_checks,
        "work_counters": work_counters,
        "events": events,
        "end_active_leases": end_active_leases,
    }
    results = oracle.evaluate_trace(trace, selected)
    passed_all = all(g0_checks.values()) and all(r.passed for r in results)
    return {
        "schema": "fluid-blackbox-receipt/v1",
        "verdict": "PASS" if passed_all else "FAIL",
        "oracle_sha256": oracle.oracle_sha256(),
        "target": target_name,
        "language": lang,
        "seed": seed,
        "g0_passed": all(g0_checks.values()),
        "g0_checks": g0_checks,
        "final_state_hash": cont_hash[:16],
        "scaling_ratio": round(scaling_ratio, 2),
        "pairs_exact_ok": pairs_exact_ok,
        "cards_checked": selected,
        "passed_cards": [r.card_id for r in results if r.passed],
        "failed_cards": [
            {
                "card_id": r.card_id,
                "always_ok": r.always_ok,
                "sometimes_ok": r.sometimes_ok,
                "always_failures": r.always_failures,
                "missed_witnesses": [k for k, v in r.witnesses.items() if not v],
            }
            for r in results
            if not r.passed
        ],
    }
