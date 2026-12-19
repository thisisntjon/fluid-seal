# Unprimed 3-Arm Black-Box Benchmark (`eval-v2-lite`, 2026-12-11)

## Pre-Registered Gate 1 Verdict: **`FALSIFIED_PIVOT_TO_POSTBUILD_ORACLE`**

Before building a larger pre-build prompt/card pack, we ran a blinded 3-arm black-box experiment across 6 fresh domains (4 Python, 2 Node.js ESM) and 3 seeds (`17, 42, 99`) using identical `flash` builders with **zero trace-schema priming** (`ENGINE_API.md` only):

| Arm | Prompt Treatment | Total Cards Passed | G0 Functional | Notes |
|---|---|---:|---:|---|
| **Arm A** | Plain product brief + API stub | `36 / 42` (`6/7` all 6 tasks) | `6 / 6` | Failed `FM-007` (`hops=15 > max=8`) on 6/6 tasks |
| **Arm A+** | Same + token-matched generic engineering checklist (`CHECKLIST_A_PLUS.md`) | `36 / 42` (`6/7` all 6 tasks) | `6 / 6` | **`+0.0` lift over Arm A**; failed `FM-007` on 6/6 tasks |
| **Arm B** | Same + failure-mode cards (`FM-001`-`FM-007`) | `42 / 42` (`7/7` all 6 tasks) | `6 / 6` | Paired permutation `p = 0.0156`, lift confined to **1/7** cards (`FM-007`) |

Because our pre-registered confirmation rule required lift across **`>= 3` distinct failure modes**, Gate 1 honestly fired **pivot to post-build black-box oracle** rather than claiming broad pre-build card transfer on clean greenfield single-file code.

## Post-Build Repair Proof (`REPAIR_RECEIPT.json`)
Handing two failing Arm A builds (Python `T1` and Node.js `T5`) **only** the raw black-box failure receipt (`FM-007: reaction_cascade exceeded cap: observed=15, max=8`, zero failure-mode cards) repaired both **`6/7 -> 7/7` across `3/3` seeds** in **1 single repair turn**, and both passed live Same-Bytes `CapsuleHost` admission (`python -I` / `node --permission`).

## Methodological Disclosure & Local-Model Boundary
Readers auditing these receipts should weigh two important limits directly:
1. **`FM-007` constant asymmetry (`max = 8`):** All 12/12 Arm A and Arm A+ failures were `FM-007: reaction_cascade[0] exceeded cap: observed=15, max=8, terminated=True` (Arm A and Arm A+ passed `36/36` on `FM-001`-`FM-006`). Neither `ENGINE_API.md` (`trigger_chain`) nor `CHECKLIST_A_PLUS.md` specified the exact numeric bound `8`, whereas the `FM-007` card given to Arm B mentioned `max_depth <= 8` and `oracle.py` requires exact boundary witness `observed_depth == 8`. Consequently, both the Arm B lift (`p = 0.0156`) and the `2/2` Bet 2 repair reflect **spec-bound disclosure via failure receipts** rather than general autonomous repair of arbitrary algorithmic bugs.
2. **Small-model local repair boundary (2026-12-12 RTX 5080 follow-up):** Testing single-turn repair across all 7 cards (`FM-001`-`FM-007`) on local 14B open models (`qwen2.5-coder:14b-32k` and `qwen3:14b-32k`) yielded only **`1/7` repaired** (`FM-005` only) from raw receipts due to patch-indentation drift and cross-card regressions, and a follow-up prompt-recipe ablation reached `3/7` but **failed** its no-regression gate by introducing an `AttributeError` G0 regression in `FM-003`. Post-build oracle receipts reliably *detect* defects and prevent bad merges; reliable autonomous multi-card *repair* depends strongly on model capability and patch-application tooling.

## Reproduce the 7/7 Harness Self-Test
```bash
python benchmarks/eval-v2-lite/verify_harness.py
```
This runs `fluid_seal.blackbox.probe_worker` against `golden_ref.py` (`7/7` clean) and 7 surgical mutants (`7/7` killed, including catching an `O(N^2)` naive neighbor loop via empirical scaling ratio).
