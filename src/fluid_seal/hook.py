"""Tamper-pinned external holdout gate for pre-commit, CI, and IDE Stop hooks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fluid_seal import blackbox, oracle

PKG_ROOT = Path(__file__).resolve().parent
TCB_MODULES: tuple[str, ...] = (
    "__init__.py",
    "__main__.py",
    "blackbox.py",
    "capsule.py",
    "cli.py",
    "diff_oracle.py",
    "hook.py",
    "oracle.py",
)


def tcb_sha256() -> str:
    """Return full 64-char LF-normalized SHA-256 across all core verifier TCB modules."""
    h = hashlib.sha256()
    for rel in TCB_MODULES:
        p = PKG_ROOT / rel
        if not p.is_file():
            raise FileNotFoundError(f"missing fluid-seal TCB module: {rel}")
        norm = p.read_bytes().replace(b"\r\n", b"\n")
        h.update(f"{rel}\0{len(norm)}\0".encode("utf-8"))
        h.update(norm)
        h.update(b"\n")
    return h.hexdigest()


def _pin_matches(expected_pin: str, actual_sha: str) -> bool:
    pin = expected_pin.strip().lower()
    return len(pin) >= 12 and actual_sha.startswith(pin)


def run_pinned_hook(
    *,
    pin_oracle: str | None = None,
    pin_tcb: str | None = None,
    cards: list[str] | None = None,
    adapter_cmd: str | None = None,
    knockout: bool = False,
    blackbox_cmd: str | None = None,
    lang: str = "python",
    seeds: tuple[int, ...] = (42,),
    receipt_path: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run an external holdout check pinned to oracle.py and/or full-package TCB SHA-256.

    Exit codes:
      0 -> PASS
      1 -> FAIL or TEST_THEATER_DETECTED
      2 -> ORACLE_TAMPER_DETECTED, TCB_TAMPER_DETECTED, or CONFIG_ERROR
    """
    actual_oracle_sha = oracle.oracle_sha256()
    actual_tcb_sha = tcb_sha256()

    if not pin_oracle and not pin_tcb:
        report: dict[str, Any] = {
            "schema": "fluid-hook-receipt/v1",
            "verdict": "CONFIG_ERROR",
            "error": "must pass --pin-oracle and/or --pin-tcb",
            "oracle_sha256": actual_oracle_sha,
            "tcb_sha256": actual_tcb_sha,
        }
        _write_receipt(receipt_path, report)
        return 2, report

    if pin_oracle and not _pin_matches(pin_oracle, actual_oracle_sha):
        report = {
            "schema": "fluid-hook-receipt/v1",
            "verdict": "ORACLE_TAMPER_DETECTED",
            "expected_oracle_sha256": pin_oracle,
            "actual_oracle_sha256": actual_oracle_sha,
            "tcb_sha256": actual_tcb_sha,
        }
        _write_receipt(receipt_path, report)
        return 2, report

    if pin_tcb and not _pin_matches(pin_tcb, actual_tcb_sha):
        report = {
            "schema": "fluid-hook-receipt/v1",
            "verdict": "TCB_TAMPER_DETECTED",
            "expected_tcb_sha256": pin_tcb,
            "actual_tcb_sha256": actual_tcb_sha,
            "oracle_sha256": actual_oracle_sha,
        }
        _write_receipt(receipt_path, report)
        return 2, report

    if cards is not None and len(cards) == 0:
        report = {
            "schema": "fluid-hook-receipt/v1",
            "verdict": "CONFIG_ERROR",
            "error": "cards list cannot be empty",
            "oracle_sha256": actual_oracle_sha,
            "tcb_sha256": actual_tcb_sha,
        }
        _write_receipt(receipt_path, report)
        return 2, report

    selected = cards if cards is not None else sorted(oracle.ORACLES.keys())

    if blackbox_cmd:
        if len(seeds) == 0:
            report = {
                "schema": "fluid-hook-receipt/v1",
                "mode": "blackbox",
                "verdict": "CONFIG_ERROR",
                "error": "seeds list cannot be empty in blackbox mode",
                "oracle_sha256": actual_oracle_sha,
                "tcb_sha256": actual_tcb_sha,
            }
            _write_receipt(receipt_path, report)
            return 2, report
        try:
            seed_reports = [
                blackbox.probe_worker(blackbox_cmd, "hook-blackbox", lang, seed=s, card_ids=selected)
                for s in seeds
            ]
        except Exception as exc:  # noqa: BLE001
            report = {
                "schema": "fluid-hook-receipt/v1",
                "mode": "blackbox",
                "verdict": "FAIL",
                "error": f"{type(exc).__name__}: {exc}",
                "oracle_sha256": actual_oracle_sha,
                "tcb_sha256": actual_tcb_sha,
                "cards_checked": selected,
                "seeds": list(seeds),
            }
            _write_receipt(receipt_path, report)
            return 1, report

        all_pass = all(r["verdict"] == "PASS" for r in seed_reports)
        report = {
            "schema": "fluid-hook-receipt/v1",
            "mode": "blackbox",
            "verdict": "PASS" if all_pass else "FAIL",
            "oracle_sha256": actual_oracle_sha,
            "tcb_sha256": actual_tcb_sha,
            "cards_checked": selected,
            "seeds": list(seeds),
            "seed_reports": seed_reports,
        }
        _write_receipt(receipt_path, report)
        return (0 if all_pass else 1), report

    if adapter_cmd:
        try:
            if knockout:
                inner = oracle.run_knockout_suite(adapter_cmd, selected)
                verdict = inner["verdict"]
            else:
                tr, tr_sha = oracle.run_adapter(adapter_cmd)
                res = oracle.evaluate_trace(tr, selected)
                passed = all(r.passed for r in res)
                verdict = "PASS" if passed else "FAIL"
                inner = {
                    "verdict": verdict,
                    "baseline_trace_sha256": tr_sha[:16],
                    "failed_cards": [r.card_id for r in res if not r.passed],
                }
        except Exception as exc:  # noqa: BLE001
            report = {
                "schema": "fluid-hook-receipt/v1",
                "mode": "adapter-knockout" if knockout else "adapter",
                "verdict": "FAIL",
                "error": f"{type(exc).__name__}: {exc}",
                "oracle_sha256": actual_oracle_sha,
                "tcb_sha256": actual_tcb_sha,
                "cards_checked": selected,
            }
            _write_receipt(receipt_path, report)
            return 1, report

        report = {
            "schema": "fluid-hook-receipt/v1",
            "mode": "adapter-knockout" if knockout else "adapter",
            "verdict": verdict,
            "oracle_sha256": actual_oracle_sha,
            "tcb_sha256": actual_tcb_sha,
            "cards_checked": selected,
            "result": inner,
        }
        _write_receipt(receipt_path, report)
        return (0 if verdict == "PASS" else 1), report

    report = {
        "schema": "fluid-hook-receipt/v1",
        "verdict": "CONFIG_ERROR",
        "error": "must pass either adapter_cmd or blackbox_cmd",
        "oracle_sha256": actual_oracle_sha,
        "tcb_sha256": actual_tcb_sha,
    }
    _write_receipt(receipt_path, report)
    return 2, report


def _write_receipt(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
