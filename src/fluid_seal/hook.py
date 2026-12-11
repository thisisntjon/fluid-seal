"""Tamper-pinned external holdout gate for pre-commit, CI, and IDE Stop hooks."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fluid_seal import blackbox, oracle


def run_pinned_hook(
    *,
    pin_oracle: str,
    cards: list[str] | None = None,
    adapter_cmd: str | None = None,
    knockout: bool = False,
    blackbox_cmd: str | None = None,
    lang: str = "python",
    seeds: tuple[int, ...] = (42,),
    receipt_path: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run an external holdout check pinned to an exact oracle SHA-256 prefix or full digest.

    Exit codes:
      0 -> PASS
      1 -> FAIL or TEST_THEATER_DETECTED
      2 -> ORACLE_TAMPER_DETECTED or invalid configuration
    """
    actual_sha = oracle.oracle_sha256()
    pin = pin_oracle.strip().lower()
    if len(pin) < 12 or not actual_sha.startswith(pin):
        report = {
            "schema": "fluid-hook-receipt/v1",
            "verdict": "ORACLE_TAMPER_DETECTED",
            "expected_oracle_sha256": pin_oracle,
            "actual_oracle_sha256": actual_sha,
        }
        _write_receipt(receipt_path, report)
        return 2, report

    selected = cards or sorted(oracle.ORACLES.keys())

    if blackbox_cmd:
        seed_reports = [
            blackbox.probe_worker(blackbox_cmd, "hook-blackbox", lang, seed=s, card_ids=selected)
            for s in seeds
        ]
        all_pass = all(r["verdict"] == "PASS" for r in seed_reports)
        report = {
            "schema": "fluid-hook-receipt/v1",
            "mode": "blackbox",
            "verdict": "PASS" if all_pass else "FAIL",
            "oracle_sha256": actual_sha,
            "cards_checked": selected,
            "seeds": list(seeds),
            "seed_reports": seed_reports,
        }
        _write_receipt(receipt_path, report)
        return (0 if all_pass else 1), report

    if adapter_cmd:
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
        report = {
            "schema": "fluid-hook-receipt/v1",
            "mode": "adapter-knockout" if knockout else "adapter",
            "verdict": verdict,
            "oracle_sha256": actual_sha,
            "cards_checked": selected,
            "result": inner,
        }
        _write_receipt(receipt_path, report)
        return (0 if verdict == "PASS" else 1), report

    report = {
        "schema": "fluid-hook-receipt/v1",
        "verdict": "CONFIG_ERROR",
        "error": "must pass either adapter_cmd or blackbox_cmd",
    }
    _write_receipt(receipt_path, report)
    return 2, report


def _write_receipt(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
