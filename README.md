# `fluid-seal`

[![CI](https://github.com/thisisntjon/fluid-seal/actions/workflows/ci.yml/badge.svg)](https://github.com/thisisntjon/fluid-seal/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

**Stop AI coding agents from faking green tests.** Zero-dependency, tamper-pinned post-build behavioral oracle and Stop hook (`Python 3.11+` stdlib only, MIT).

## Why This Exists
AI coding agents routinely ship green unit tests while breaking real behavioral invariants: off-model state that breaks mid-flight cloning (`WeakKeyDictionary`), spatial indexes tested in isolation while the hot loop scans `O(N^2)`, split read models, leaked leases, or stale post-rollback writes.

`fluid-seal` sits **outside** the code under test and checks seven failure classes (`FM-001`-`FM-007`) with a three-legged gate:
1. **Always:** The invariant holds across every observed step/event.
2. **Sometimes:** The boundary or hazard witness actually fired (blocks vacuous idle passes).
3. **Knockout / External Probe:** Surgical mutants must flip `PASS -> FAIL` (`--knockout`, catching test theater), or `fluid-seal blackbox` drives a `--serve` worker externally over stdin/stdout JSON-RPC with zero self-reported traces.

Every hook run verifies `--pin-tcb` (LF-normalized SHA-256 across all 8 core verifier modules) and/or `--pin-oracle` and emits a structured JSON receipt.

## 30-Second Quickstart (After `pip install`, No Clone Needed)

```bash
pip install git+https://github.com/thisisntjon/fluid-seal.git

# 1. Watch green unit tests miss 3 planted bugs -> fluid-seal catches all 3 -> fixed PASS
fluid-seal demo

# 2. Print tamper-pin hashes (full verifier TCB + oracle.py)
fluid-seal tcb-hash
fluid-seal oracle-hash

# 3. Generate pinned pre-commit, GitHub Actions, Claude Code Stop-hook, and SKILL.md recipes
fluid-seal init-recipes --dir ./recipes
```

Sample `fluid-seal demo` output:
```text
=== fluid-seal spatial-drift-demo ===
Oracle SHA-256: 231402fe73319e73...
TCB SHA-256:    dd9972468db3cb63...
[Stage 1] Standard unit tests on buggy code (3 bugs planted): PASS (100% GREEN - missed all 3!)
[Stage 2a] fluid-seal catches clone drift (FM-002):           CAUGHT (FAIL rc=1)
[Stage 2b] fluid-seal catches unwired spatial index (FM-006): CAUGHT (FAIL rc=1)
[Stage 2c] Epoch fence catches monotonic epoch break:         CAUGHT (corrupt tick 99 detected)
[Stage 3a] Fixed sim passes fluid-seal hook + knockouts:      PASS (3/3 knockouts killed)
[Stage 3b] Fixed commit path enforces monotonic epoch fence:  PASS (StaleEpochError refused 2/2)
OVERALL VERDICT: PASS
```

## Claude Code & Cursor Stop-Hook Support (`--protocol`)
Standard CLI mode returns `0` (`PASS`), `1` (`FAIL` / `TEST_THEATER_DETECTED`), or `2` (`TCB_TAMPER_DETECTED` / `ORACLE_TAMPER_DETECTED` / `CONFIG_ERROR`).

For AI agent Stop hooks (where Claude Code treats exit `1` as non-blocking fail-open), pass `--protocol claude-stop` (blocks with exit `2` + JSON `{"decision":"block"}` and guards against infinite loops via stdin `stop_hook_active`) or `--protocol cursor-stop` (emits `{"followup_message": ...}` with `loop_count` cap):

```bash
fluid-seal hook \
  --protocol claude-stop \
  --adapter "python -m fluid_seal._demo.seal_adapter --bug none" \
  --cards FM-001 FM-002 FM-006 \
  --knockout \
  --pin-tcb "$(fluid-seal tcb-hash)"
```

## From a Repository Clone (Cross-Language Examples & Benchmarks)

```bash
git clone https://github.com/thisisntjon/fluid-seal.git && cd fluid-seal
pip install -e .

# Cross-language trace emitters with surgical knockouts (7/7 killed)
fluid-seal check --adapter "python examples/python_emitter.py" --knockout
fluid-seal check --adapter "node examples/node_emitter.mjs" --knockout

# External black-box `--serve` workers (Python & Node.js)
fluid-seal blackbox --cmd "python -I examples/reference_worker.py --serve" --lang python --seeds 17,42,99
fluid-seal blackbox --cmd "python -I examples/broken_fm007_worker.py --serve" --lang python --seeds 42
fluid-seal blackbox --cmd "node --permission examples/reference_worker.mjs --serve" --lang javascript --seeds 17,42,99

# Read-only Hearsay save/reload determinism & epistemic wrapper (offline stub or public sim.mjs)
python examples/hearsay-determinism-wrapper/hearsay_seal_adapter.py \
  --sim-module examples/hearsay-determinism-wrapper/sample_stub_sim.mjs \
  --seeds 1,2,42 \
  --verify

# Reproduce the 7/7 external black-box harness self-test (including O(N^2) scaling catch)
python benchmarks/eval-v2-lite/verify_harness.py
```

## Same-Bytes Capsule Host (`fluid_seal.capsule`) & Differential Oracle (`fluid_seal.diff_oracle`)
- **`fluid_seal.capsule.CapsuleHost`:** Ingests a single worker file into a read-only SHA-256 Content-Addressed Store, verifies those exact bytes via `fluid_seal.blackbox` (`python -I` / `node --permission`), runs hotswapped capsules through `PROBATION` without overwriting `lkg_cap` (keeping `genesis_lkg_cap` immutable), enforces a monotonic `epoch` fence (`StaleEpochError`), and executes 1-tick `rollback_lkg()` + SHA quarantine on probation faults.
- **`fluid_seal.diff_oracle`:** Zero-dependency lossless float/tuple differential parity (`evaluate_differential_parity`, `check_two_run_determinism`), four-mode `StranglerRouter` (`auto`/`strict`/`off`/`shadow` with isolated shadow error counting), secret-stripping `safe_subprocess_env`, and dates-only `ssr-receipt-envelope/v1` builders (`build_ssr_envelope`).

## Checked Failure Classes
| ID | Failure Class | What Breaks |
|---|---|---|
| `FM-001` | Test theater / inert loop | 0 ticks executed or 0 state deltas |
| `FM-002` | Hidden state / determinism drift | Save/reload hash diverges after PRNG advances |
| `FM-003` | Split read model & clamped stat drift | Resolved incident stays active in query view, or clamped `+delta/-delta` loses base value |
| `FM-004` | Omniscient truth leak | Non-witness actor's beliefs change on unwitnessed secret action |
| `FM-005` | Unleased resource contention | Dual exclusive lease grant, non-finite TTL, or leaked end-of-run lease |
| `FM-006` | Unwired spatial index / scaling cliff | Quadratic neighbor scaling or zero spatial index hits |
| `FM-007` | Missing caps / idempotency / habituation | Repeatable clue farm, reaction cascade > depth 8, or non-decaying repeated signal |

## Empirical Benchmark & Explicit Limits
- Full receipts and methodological disclosures (including `FM-007` `max=8` spec asymmetry and local 14B negative repair boundaries) are in [`benchmarks/eval-v2-lite/RESULTS.md`](benchmarks/eval-v2-lite/RESULTS.md).
- Interactive browser Knockout Workbench: [simoneresearch.com/work/fluid-software/#workbench](https://simoneresearch.com/work/fluid-software/#workbench)
- **Trust boundary:** `--pin-tcb` and `--pin-oracle` detect accidental drift and edits inside the verifier package, but self-hashing in Python cannot defend against an agent that has write access to the verifier's own `site-packages` or `PYTHONPATH`. Run `fluid-seal` from an agent-unwritable external venv or CI runner (`python -I -m fluid_seal`) for real tamper resistance.
- `fluid-seal` checks the seven documented failure classes above and does not prove absence of unknown bugs. In `--adapter` mode, the emitter controls its trace; use `fluid-seal blackbox` when zero trust in self-reported traces is required.

## Zero-Dep Agent Verification Stack (Simone Systems Research)
All three tools are MIT-licensed, Python 3.11+ standard-library only, and independently installable:

| Lifecycle Stage | Tool | Role |
|---|---|---|
| **1. Pre-execution (`PreToolUse`)** | [`claude-hook-bench`](https://github.com/thisisntjon/claude-hook-bench) | Blocks secret exfiltration, session taint, and unpinned tool calls before execution |
| **2. Post-build (`Stop` / CI)** | **`fluid-seal`** *(this repo)* | Tamper-pinned behavioral holdout, knockout verification, and Same-Bytes CAS rollback |
| **3. Receipt & Audit Verification** | [`ssr-verify`](https://github.com/thisisntjon/ssr-verify) | Validates `ssr-receipt-envelope/v1` receipts, SARIF 2.1.0 outputs, and benchmark errata |
