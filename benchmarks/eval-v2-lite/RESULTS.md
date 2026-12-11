# Unprimed 3-Arm Black-Box Benchmark (`eval-v2-lite`, 2026-12-11)

## Pre-Registered Gate 1 Verdict: **`FALSIFIED_PIVOT_TO_POSTBUILD_ORACLE`**

Before building a larger pre-build prompt/card pack, we ran a blinded 3-arm black-box experiment across 6 fresh domains (4 Python, 2 Node.js ESM) and 3 seeds (`17, 42, 99`) using identical `flash` builders with **zero trace-schema priming** (`ENGINE_API.md` only):

| Arm | Prompt Treatment | Total Cards Passed | G0 Functional | Notes |
|---|---|---:|---:|---|
| **Arm A** | Plain product brief + API stub | `36 / 42` (`6/7` all 6 tasks) | `6 / 6` | Failed `FM-007` (`hops=15 > max=8`) on 6/6 tasks |
| **Arm A+** | Same + token-matched generic engineering checklist (`CHECKLIST_A_PLUS.md`) | `36 / 42` (`6/7` all 6 tasks) | `6 / 6` | **`+0.0` lift over Arm A**; failed `FM-007` on 6/6 tasks |
| **Arm B** | Same + failure-mode cards (`FM-001`–`FM-007`) | `42 / 42` (`7/7` all 6 tasks) | `6 / 6` | Paired permutation `p = 0.0156`, lift confined to **1/7** cards (`FM-007`) |

Because our pre-registered confirmation rule required lift across **`>= 3` distinct failure modes**, Gate 1 honestly fired **pivot to post-build black-box oracle** rather than claiming broad pre-build card transfer on clean greenfield single-file code.

## Post-Build Repair Proof (`REPAIR_RECEIPT.json`)
Handing two failing Arm A builds (Python `T1` and Node.js `T5`) **only** the raw black-box failure receipt (`FM-007: reaction_cascade exceeded cap: observed=15, max=8`, zero failure-mode cards) repaired both **`6/7 -> 7/7` across `3/3` seeds** in **1 single repair turn**, and both passed live Same-Bytes `CapsuleHost` admission (`python -I` / `node --permission`).

## Reproduce the 7/7 Harness Self-Test
```bash
python benchmarks/eval-v2-lite/verify_harness.py
```
This runs `fluid_seal.blackbox.probe_worker` against `golden_ref.py` (`7/7` clean) and 7 surgical mutants (`7/7` killed, including catching an `O(N^2)` naive neighbor loop via empirical scaling ratio).
