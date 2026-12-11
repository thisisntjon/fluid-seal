"""Reproducible 7/7 harness knockout self-test for `fluid-seal` black-box oracle.

Proves `fluid_seal.blackbox.probe_worker` passes 7/7 on `golden_ref.py` AND kills 7/7
surgical fault mutants (including a real O(N^2) naive neighbor loop for FM-006).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
PKG_SRC = BENCH_DIR.parent.parent / "src"
if PKG_SRC.is_dir():
    sys.path.insert(0, str(PKG_SRC))

from fluid_seal import blackbox  # noqa: E402

GOLDEN = BENCH_DIR / "golden_ref.py"

MUTANTS = [
    ("FM-001", "fm001_inert"),
    ("FM-002", "fm002_drop_prng"),
    ("FM-003", "fm003_clamped_delta"),
    ("FM-004", "fm004_leak_global"),
    ("FM-005", "fm005_drop_excl"),
    ("FM-006", "fm006_naive_n2"),
    ("FM-007", "fm007_uncapped_chain"),
]


def main() -> int:
    clean_cmd = f'"{sys.executable}" -I "{GOLDEN}" --serve'
    clean = blackbox.probe_worker(clean_cmd, "golden-clean", "python", seed=42)
    assert clean["g0_passed"], f"golden failed G0: {clean['g0_checks']}"
    assert len(clean["passed_cards"]) == 7, f"golden failed cards: {clean['failed_cards']}"

    killed = []
    for target_card, mutant in MUTANTS:
        m_cmd = f'"{sys.executable}" -I "{GOLDEN}" --serve --mutant {mutant}'
        rep = blackbox.probe_worker(m_cmd, f"golden-{mutant}", "python", seed=42)
        failed_ids = [f["card_id"] for f in rep["failed_cards"]]
        killed.append({
            "card": target_card,
            "mutant": mutant,
            "killed": target_card in failed_ids,
            "scaling_ratio": rep["scaling_ratio"],
            "failed_ids": failed_ids,
        })

    ok = all(k["killed"] for k in killed)
    out = {
        "schema": "fluid-eval-v2-harness-selftest/v1",
        "ok": ok,
        "clean_passed": f"{len(clean['passed_cards'])}/7",
        "clean_scaling_ratio": clean["scaling_ratio"],
        "mutants_killed": f"{sum(1 for k in killed if k['killed'])}/{len(killed)}",
        "details": killed,
    }
    print(json.dumps(out, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
