# `fluid-seal`

Zero-dependency, language-agnostic post-build behavioral holdout & knockout verification CLI (Python 3.11+ stdlib only, MIT license).

## What It Does
AI coding agents and refactors routinely produce unit tests that stay green while real behavioral invariants break—inert loops, dropped PRNG save state, split read models, omniscient visibility leaks, leaked resource leases, unwired spatial indexes, or uncapped reaction chains.

`fluid-seal` sits **outside** the code under test and checks seven cross-language failure classes (`FM-001`–`FM-007`) with a three-legged gate:
1. **Always:** The invariant holds across every step/event.
2. **Sometimes:** The hazard or boundary witness actually fired (blocks vacuous idle passes).
3. **Knockout / External Probe:** Either a surgical mutant flips `PASS -> FAIL` (`--knockout`, catching test theater) or `fluid-seal blackbox` drives the binary externally over stdin/stdout JSON-RPC with zero self-reported traces.

Every run pins the oracle's own SHA-256 (`--pin-oracle`) so an agent cannot edit the verifier to force a pass, and emits a structured JSON receipt.

## 60-Second Quickstart

```bash
# Install directly from GitHub (zero third-party dependencies, Python 3.11+)
pip install git+https://github.com/thisisntjon/fluid-seal.git

# 1. Print the pinned SHA-256 of the bundled oracle
fluid-seal oracle-hash

# 2. Verify cross-language trace emitters with surgical knockouts (7/7 killed)
fluid-seal check --adapter "python examples/python_emitter.py" --knockout
fluid-seal check --adapter "node examples/node_emitter.mjs" --knockout

# 3. Verify standalone `--serve` workers externally (zero self-reported traces)
fluid-seal blackbox --cmd "python -I examples/reference_worker.py --serve" --lang python --seeds 17,42,99
fluid-seal blackbox --cmd "python -I examples/broken_fm007_worker.py --serve" --lang python --seeds 42  # catches FM-007
fluid-seal blackbox --cmd "node --permission examples/reference_worker.mjs --serve" --lang javascript --seeds 17,42,99

# 4. Run as a tamper-pinned pre-commit / CI / IDE Stop hook
fluid-seal hook \
  --blackbox-cmd "python -I examples/reference_worker.py --serve" \
  --lang python \
  --seeds 17,42,99 \
  --pin-oracle "$(fluid-seal oracle-hash)" \
  --receipt .fluid-seal-receipt.json

# 5. Generate drop-in pre-commit, GitHub Actions, IDE Stop hook, and SKILL.md recipes
fluid-seal init-recipes --dir ./recipes

# 6. Run the 1-command runnable demo (green unit tests vs 3 caught regressions + fixed PASS)
python examples/spatial-drift-demo/run_demo.py

# 7. Run the read-only Hearsay determinism & epistemic isolation wrapper (offline stub or public sim.mjs)
python examples/hearsay-determinism-wrapper/hearsay_seal_adapter.py \
  --sim-module examples/hearsay-determinism-wrapper/sample_stub_sim.mjs \
  --seeds 1,2,42 \
  --verify

# 8. Reproduce the 7/7 external black-box harness self-test (including O(N^2) scaling catch)
python benchmarks/eval-v2-lite/verify_harness.py
```

## Same-Bytes Capsule Host (`fluid_seal.capsule`) & Differential Oracle (`fluid_seal.diff_oracle`)
`fluid_seal.capsule.CapsuleHost` ingests a single worker file into a host-owned read-only Content-Addressed Store (full 64-char SHA-256), verifies **those exact bytes** via `fluid_seal.blackbox` (`python -I` / `node --permission`), runs newly swapped capsules through a finite `PROBATION` window without overwriting `lkg_cap` (keeping `genesis_lkg_cap` permanently immutable), enforces a monotonic `epoch` fence (`StaleEpochError` / `assert_epoch_authority` / `commit_external_state`) to refuse late stale-epoch mutations, and triggers an instant 1-tick `rollback_lkg()` + SHA quarantine on any probation crash or timeout.

`fluid_seal.diff_oracle` provides zero-dependency lossless float/tuple differential parity checking (`evaluate_differential_parity`, `check_two_run_determinism`), a four-mode `StranglerRouter` (`auto`/`strict`/`off`/`shadow`), secret-stripping `safe_subprocess_env`, and dates-only `ssr-receipt-envelope/v1` builders (`build_ssr_envelope`).

## Empirical Benchmark (`benchmarks/eval-v2-lite/`)
Full receipts (`RESULTS.md`, `grade_results.json`, `REPAIR_RECEIPT.json`) for our unprimed 3-arm black-box eval (`Arm A` `36/42` vs. `Arm A+` generic checklist `36/42` vs. `Arm B` `42/42`, honest Gate-1 pivot to post-build oracle, and `6/7 -> 7/7` 1-turn post-build repair across Python & Node.js).

Interactive browser workbench & background: [simoneresearch.com/work/fluid-software/](https://simoneresearch.com/work/fluid-software/)

## Exit Codes (`fluid-seal hook`)
- `0` — `PASS` (all selected cards passed `always` + `sometimes`, and knockouts killed if enabled)
- `1` — `FAIL` or `TEST_THEATER_DETECTED`
- `2` — `ORACLE_TAMPER_DETECTED` or invalid configuration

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

## Explicit Limits
- `fluid-seal` tests the seven documented failure classes above on behavioral traces or the `--serve` black-box protocol. Passing `7/7` hardens against those known failure modes and does **not** constitute a formal proof or guarantee immunity to unknown bugs.
- In `--adapter` mode, the emitter controls the trace it prints; use `fluid-seal blackbox` whenever you want zero trust in self-reported traces.
- Built-in black-box scaling checks (`FM-006`) compare `N=30` vs. `N=300` median wall-clock duration and exact Euclidean pair counts; extreme host CPU contention can add timing variance.
