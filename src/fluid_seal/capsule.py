"""Same-Bytes Capsule Microkernel (`fluid_seal.capsule`) — zero external dependencies.

Guarantees that the exact bytes verified by the external black-box oracle are the exact
bytes executed in production:
  - Read-only Content-Addressed Store (full 64-char SHA-256) eliminates staging TOCTOU.
  - Isolated execution (`python -I` / `node --permission`) with bounded step timeouts.
  - Probation watchdog + instant 1-tick `rollback_lkg()` + immutable `genesis_lkg_cap`
    + permanent SHA-256 quarantine on probation fault.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fluid_seal import blackbox, hook, oracle

NODE_EXE = shutil.which("node")
ALL_CARDS = sorted(oracle.ORACLES.keys())


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _split_cmd(cmd: str) -> list[str]:
    raw = shlex.split(cmd, posix=False)
    return [a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in ('"', "'") else a for a in raw]


def _readline_with_timeout(proc: subprocess.Popen[str], timeout_s: float) -> str:
    assert proc.stdout is not None
    out_q: queue.Queue[str | BaseException] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            out_q.put(proc.stdout.readline())
        except BaseException as exc:  # noqa: BLE001
            out_q.put(exc)

    threading.Thread(target=_reader, daemon=True).start()
    try:
        item = out_q.get(timeout=timeout_s)
    except queue.Empty as exc:
        raise TimeoutError(f"capsule read timed out after {timeout_s}s") from exc
    if isinstance(item, BaseException):
        raise item
    return item


@dataclass(frozen=True)
class CapsuleRef:
    sha256: str
    cas_path: Path
    runtime: str  # "python" | "javascript"
    filename: str


class StaleEpochError(RuntimeError):
    """Raised when a stale caller/coroutine attempts a mutation after swap or rollback."""

    code = "LATE_MUTATION_REFUSED"


@dataclass
class CapsuleSlot:
    name: str
    active_cap: CapsuleRef
    lkg_cap: CapsuleRef
    genesis_lkg_cap: CapsuleRef
    seed: int = 42
    actor_count: int = 12
    epoch: int = 1
    status: str = "HEALTHY"  # HEALTHY | PROBATION | DEGRADED
    probation_remaining: int = 0
    proc: subprocess.Popen[str] | None = None
    quarantined_shas: set[str] = field(default_factory=set)
    fault_packets: list[dict[str, Any]] = field(default_factory=list)
    late_mutations_refused: int = 0


class CapsuleHost:
    """Zero-dependency Same-Bytes CAS + Probation + Instant LKG Rollback Host."""

    def __init__(self, db_path: str | Path, cas_dir: str | Path, step_timeout_s: float = 2.0) -> None:
        self.db_path = str(db_path)
        self.cas_dir = Path(cas_dir)
        self.cas_dir.mkdir(parents=True, exist_ok=True)
        self.step_timeout_s = float(step_timeout_s)
        self.conn = sqlite3.connect(self.db_path)
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS essential_state (slot TEXT PRIMARY KEY, tick INTEGER NOT NULL, ver INTEGER NOT NULL, summary TEXT NOT NULL)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS event_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, tick INTEGER, slot TEXT, epoch INTEGER, kind TEXT, payload TEXT)"
        )
        self.conn.commit()
        self.slots: dict[str, CapsuleSlot] = {}
        self.host_tick = 0

    def close(self) -> None:
        for slot in self.slots.values():
            self._terminate(slot.proc)
            slot.proc = None
        self.conn.close()

    def ingest_capsule(self, staging_path: str | Path, runtime: str) -> CapsuleRef:
        if runtime not in ("python", "javascript"):
            raise ValueError(f"unsupported runtime: {runtime!r}")
        src = Path(staging_path)
        if not src.is_file():
            raise FileNotFoundError(f"capsule artifact not found: {src}")
        raw = src.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        dest_dir = self.cas_dir / digest
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if not dest.exists():
            dest.write_bytes(raw)
            os.chmod(dest, stat.S_IREAD)
        elif _sha256_file(dest) != digest:
            raise RuntimeError(f"CAS integrity violation for {digest}")
        return CapsuleRef(sha256=digest, cas_path=dest, runtime=runtime, filename=src.name)

    def _capsule_cmd(self, cap: CapsuleRef) -> str:
        if cap.runtime == "python":
            return f'"{sys.executable}" -I "{cap.cas_path}" --serve'
        if cap.runtime == "javascript":
            if not NODE_EXE:
                raise RuntimeError("node executable not found on PATH")
            return f'"{NODE_EXE}" --permission "{cap.cas_path}" --serve'
        raise ValueError(f"unsupported runtime: {cap.runtime!r}")

    @staticmethod
    def _verify_cas_integrity(cap: CapsuleRef) -> bool:
        return cap.cas_path.is_file() and _sha256_file(cap.cas_path) == cap.sha256

    @staticmethod
    def _terminate(proc: subprocess.Popen[str] | None) -> None:
        if proc is None:
            return
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def _rpc(self, proc: subprocess.Popen[str], req: dict[str, Any]) -> dict[str, Any]:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        raw = _readline_with_timeout(proc, self.step_timeout_s).strip()
        if not raw:
            raise EOFError("capsule worker exited unexpectedly")
        resp = json.loads(raw)
        if not isinstance(resp, dict) or not resp.get("ok"):
            raise RuntimeError(f"capsule RPC failed: {resp!r}")
        return resp

    def _spawn_capsule(self, cap: CapsuleRef, seed: int, actor_count: int) -> tuple[subprocess.Popen[str], dict[str, Any]]:
        if not self._verify_cas_integrity(cap):
            raise RuntimeError(f"CAS_TAMPER_DETECTED: {cap.sha256}")
        proc = subprocess.Popen(
            _split_cmd(self._capsule_cmd(cap)),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        try:
            self._rpc(proc, {"op": "init", "seed": seed, "actor_count": actor_count})
            summary = self._rpc(proc, {"op": "state_summary"})
        except Exception:
            self._terminate(proc)
            raise
        return proc, summary

    def _save_state(self, slot_name: str, tick: int, summary: dict[str, Any]) -> int:
        row = self.conn.execute("SELECT ver FROM essential_state WHERE slot = ?", (slot_name,)).fetchone()
        next_ver = (int(row[0]) + 1) if row else 1
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO essential_state (slot, tick, ver, summary) VALUES (?, ?, ?, ?)",
                (slot_name, tick, next_ver, json.dumps(summary, sort_keys=True)),
            )
        return next_ver

    def read_state(self, slot_name: str) -> tuple[dict[str, Any], int, int]:
        row = self.conn.execute("SELECT tick, ver, summary FROM essential_state WHERE slot = ?", (slot_name,)).fetchone()
        if not row:
            return {}, 0, 0
        return json.loads(row[2]), int(row[0]), int(row[1])

    def _log_event(self, slot_name: str, epoch: int, kind: str, payload: dict[str, Any]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO event_log (tick, slot, epoch, kind, payload) VALUES (?, ?, ?, ?, ?)",
                (self.host_tick, slot_name, epoch, kind, json.dumps(payload)),
            )

    def assert_epoch_authority(self, slot_name: str, expected_epoch: int, op: str = "mutate") -> None:
        """Monotonic epoch fence: reject stale-epoch mutations after swap or rollback."""
        slot = self.slots[slot_name]
        if int(expected_epoch) != slot.epoch:
            slot.late_mutations_refused += 1
            self._log_event(
                slot_name,
                slot.epoch,
                "late_mutation_refused",
                {"op": op, "expected_epoch": int(expected_epoch), "current_epoch": slot.epoch},
            )
            raise StaleEpochError(
                f"Refused late {op!r} on slot {slot_name!r}: expected_epoch={expected_epoch} != current_epoch={slot.epoch}"
            )

    def commit_external_state(
        self,
        slot_name: str,
        expected_epoch: int,
        sim_tick: int,
        summary: dict[str, Any],
    ) -> int:
        """Commit state snapshot only if caller holds the current monotonic epoch."""
        self.assert_epoch_authority(slot_name, expected_epoch, op="commit_state")
        return self._save_state(slot_name, int(sim_tick), summary)

    def _verify_same_bytes(self, cap: CapsuleRef, cards: list[str] | None = None, seed: int = 42) -> dict[str, Any]:
        if not self._verify_cas_integrity(cap):
            return {"admitted": False, "verdict": "CAS_TAMPER_DETECTED", "sha256": cap.sha256}
        required = sorted(set(cards or ALL_CARDS))
        try:
            probe = blackbox.probe_worker(self._capsule_cmd(cap), f"cas-{cap.sha256[:12]}", cap.runtime, seed=seed, card_ids=required)
        except Exception as exc:  # noqa: BLE001
            return {"admitted": False, "verdict": "ADMISSION_ERROR", "error": str(exc), "sha256": cap.sha256}
        missing = [c for c in required if c not in probe["passed_cards"]]
        admitted = bool(probe["g0_passed"]) and len(missing) == 0
        return {
            "admitted": admitted,
            "verdict": "ADMITTED" if admitted else "ADMISSION_REJECTED",
            "sha256": cap.sha256,
            "runtime": cap.runtime,
            "oracle_sha256": oracle.oracle_sha256(),
            "tcb_sha256": hook.tcb_sha256(),
            "required_seals": required,
            "missing_seals": missing,
            "scaling_ratio": probe["scaling_ratio"],
            "failed_cards": probe["failed_cards"],
        }

    def register_slot(
        self,
        name: str,
        cap: CapsuleRef,
        seed: int = 42,
        actor_count: int = 12,
        verify: bool = True,
        cards: list[str] | None = None,
    ) -> dict[str, Any]:
        if verify:
            gate = self._verify_same_bytes(cap, cards=cards, seed=seed)
            if not gate["admitted"]:
                return {"registered": False, "verdict": gate["verdict"], "gate": gate}
        proc, summary = self._spawn_capsule(cap, seed=seed, actor_count=actor_count)
        self.slots[name] = CapsuleSlot(
            name=name,
            active_cap=cap,
            lkg_cap=cap,
            genesis_lkg_cap=cap,
            seed=seed,
            actor_count=actor_count,
            epoch=1,
            status="HEALTHY",
            proc=proc,
        )
        self._save_state(name, int(summary.get("tick", 0)), summary)
        self._log_event(name, 1, "slot_registered", {"sha256": cap.sha256, "runtime": cap.runtime})
        return {"registered": True, "verdict": "REGISTERED", "epoch": 1, "sha256": cap.sha256}

    def admit_and_hotswap(
        self,
        slot_name: str,
        cap: CapsuleRef,
        cards: list[str] | None = None,
        probation_ticks: int = 20,
        seed: int = 42,
    ) -> dict[str, Any]:
        slot = self.slots[slot_name]
        if cap.sha256 in slot.quarantined_shas:
            return {"swapped": False, "verdict": "QUARANTINED_CAPSULE", "sha256": cap.sha256}
        gate = self._verify_same_bytes(cap, cards=cards, seed=seed)
        if not gate["admitted"]:
            self._log_event(slot_name, slot.epoch, "admission_rejected", gate)
            return {"swapped": False, "verdict": gate["verdict"], "gate": gate}

        new_proc, _ = self._spawn_capsule(cap, seed=slot.seed, actor_count=slot.actor_count)
        old_proc = slot.proc
        slot.epoch += 1
        slot.active_cap = cap
        slot.proc = new_proc
        slot.status = "PROBATION" if probation_ticks > 0 else "HEALTHY"
        slot.probation_remaining = max(0, int(probation_ticks))
        if probation_ticks <= 0:
            slot.lkg_cap = cap
        self._terminate(old_proc)
        self._log_event(
            slot_name,
            slot.epoch,
            "hotswap_probation_started",
            {"sha256": cap.sha256, "runtime": cap.runtime, "probation_ticks": slot.probation_remaining},
        )
        return {
            "swapped": True,
            "verdict": "ADMITTED_AND_SWAPPED",
            "new_epoch": slot.epoch,
            "status": slot.status,
            "sha256": cap.sha256,
            "runtime": cap.runtime,
            "probation_remaining": slot.probation_remaining,
            "gate": gate,
        }

    def kill_worker(self, slot_name: str) -> dict[str, Any]:
        slot = self.slots[slot_name]
        pid = slot.proc.pid if slot.proc else None
        self._terminate(slot.proc)
        slot.proc = None
        return {"slot": slot_name, "killed_pid": pid, "epoch": slot.epoch}

    def rollback_lkg(self, slot_name: str, reason: str) -> dict[str, Any]:
        slot = self.slots[slot_name]
        bad_sha = slot.active_cap.sha256
        self._terminate(slot.proc)
        slot.proc = None
        target = slot.lkg_cap if self._verify_cas_integrity(slot.lkg_cap) else slot.genesis_lkg_cap
        proc, _ = self._spawn_capsule(target, seed=slot.seed, actor_count=slot.actor_count)
        slot.epoch += 1
        slot.active_cap = target
        slot.proc = proc
        slot.status = "HEALTHY"
        slot.probation_remaining = 0
        rec = {
            "slot": slot_name,
            "rolled_back": True,
            "reason": reason,
            "quarantined_sha256": bad_sha,
            "restored_sha256": target.sha256,
            "restored_runtime": target.runtime,
            "new_epoch": slot.epoch,
            "lights_on": True,
        }
        self._log_event(slot_name, slot.epoch, "lkg_rollback", rec)
        return rec

    def step_slot(self, slot_name: str, ticks: int = 1, expected_epoch: int | None = None) -> dict[str, Any]:
        slot = self.slots[slot_name]
        if expected_epoch is not None:
            self.assert_epoch_authority(slot_name, expected_epoch, op="step_slot")
        call_epoch = slot.epoch
        self.host_tick += 1
        if slot.status in ("HEALTHY", "PROBATION") and slot.proc is not None and slot.proc.poll() is None:
            try:
                step_resp = self._rpc(slot.proc, {"op": "step", "ticks": int(ticks)})
                summary = self._rpc(slot.proc, {"op": "state_summary"})
                self.assert_epoch_authority(slot_name, call_epoch, op="step_commit")
                sim_tick = int(step_resp.get("tick", summary.get("tick", 0)))
                ver = self._save_state(slot_name, sim_tick, summary)
                promoted = False
                if slot.status == "PROBATION":
                    slot.probation_remaining = max(0, slot.probation_remaining - 1)
                    if slot.probation_remaining == 0:
                        slot.lkg_cap = slot.active_cap
                        slot.status = "HEALTHY"
                        promoted = True
                        self._log_event(
                            slot_name,
                            slot.epoch,
                            "probation_promoted_lkg",
                            {"sha256": slot.active_cap.sha256, "runtime": slot.active_cap.runtime},
                        )
                return {
                    "host_tick": self.host_tick,
                    "sim_tick": sim_tick,
                    "state_ver": ver,
                    "status": slot.status,
                    "runtime": slot.active_cap.runtime,
                    "epoch": slot.epoch,
                    "sha256": slot.active_cap.sha256,
                    "probation_remaining": slot.probation_remaining,
                    "promoted_lkg": promoted,
                    "lights_on": True,
                    "rolled_back": False,
                }
            except Exception as exc:  # noqa: BLE001
                reason = str(exc)
        elif slot.status in ("HEALTHY", "PROBATION"):
            reason = "capsule process exited unexpectedly (kill -9)"
        else:
            safe_summary, safe_tick, safe_ver = self.read_state(slot_name)
            return {
                "host_tick": self.host_tick,
                "sim_tick": safe_tick,
                "state_ver": safe_ver,
                "status": "DEGRADED",
                "runtime": "fallback-stub",
                "epoch": slot.epoch,
                "lights_on": True,
                "rolled_back": False,
                "actors_preserved": len(safe_summary.get("actors", [])),
            }

        if slot.status == "PROBATION":
            slot.quarantined_shas.add(slot.active_cap.sha256)
            rb = self.rollback_lkg(slot_name, reason=reason)
            safe_summary, safe_tick, safe_ver = self.read_state(slot_name)
            return {
                "host_tick": self.host_tick,
                "sim_tick": safe_tick,
                "state_ver": safe_ver,
                "status": slot.status,
                "runtime": slot.active_cap.runtime,
                "epoch": slot.epoch,
                "sha256": slot.active_cap.sha256,
                "lights_on": True,
                "rolled_back": True,
                "rollback": rb,
                "actors_preserved": len(safe_summary.get("actors", [])),
            }

        self._terminate(slot.proc)
        slot.proc = None
        slot.status = "DEGRADED"
        packet = {
            "schema": "fluid-fault-packet/v1",
            "host_tick": self.host_tick,
            "slot": slot.name,
            "failed_runtime": slot.active_cap.runtime,
            "failed_sha256": slot.active_cap.sha256,
            "epoch": slot.epoch,
            "reason": reason,
        }
        slot.fault_packets.append(packet)
        self._log_event(slot_name, slot.epoch, "tripped_degraded", packet)
        safe_summary, safe_tick, safe_ver = self.read_state(slot_name)
        return {
            "host_tick": self.host_tick,
            "sim_tick": safe_tick,
            "state_ver": safe_ver,
            "status": "DEGRADED",
            "runtime": "fallback-stub",
            "epoch": slot.epoch,
            "lights_on": True,
            "rolled_back": False,
            "actors_preserved": len(safe_summary.get("actors", [])),
        }
