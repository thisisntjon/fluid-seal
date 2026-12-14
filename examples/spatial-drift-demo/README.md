# Spatial-Drift Demo (`examples/spatial-drift-demo`)

Self-contained, zero-dependency MIT example showing why passing unit tests are not enough, and how `fluid-seal` catches three behavioral regressions deterministically.

## Run in One Command

```bash
python examples/spatial-drift-demo/run_demo.py
```

Add `--json` for the machine-readable `ssr-receipt-envelope/v1` JSON output.

## What Happens

1. **Stage 1 - Standard unit tests pass 100% green (`test_unit_suite.py`)** even with all three regressions planted in `drone_sim.py`:
   - `SpatialHash` passes isolated tests even when `step()` linearly scans `drones.values()`.
   - Fresh tick-0 determinism passes even when off-model `WeakKeyDictionary` timers diverge on mid-flight `clone()`.
   - Single-epoch snapshot commit passes even when post-rollback stale-epoch writes are unfenced.
2. **Stage 2 - Tamper-pinned `fluid-seal` catches all 3 regressions deterministically:**
   - **Clone drift (`FM-002`):** `fluid-seal hook` exits `1` (`failed_cards: ["FM-002"]`).
   - **Unwired spatial index (`FM-006`):** `fluid-seal hook` exits `1` (`failed_cards: ["FM-006"]`, `0` spatial hits, `O(N*M)` scan cliff).
   - **Monotonic epoch break (`CapsuleHost`):** detects stale `epoch=1` write silently corrupting tick `1 -> 99` after rollback to `epoch=2`.
3. **Stage 3 - Fixed implementation passes every gate:**
   - `fluid-seal hook --knockout --pin-oracle <sha>` returns `PASS` (`rc=0`, `3/3` knockouts killed).
   - `CapsuleHost` monotonic epoch fence raises `StaleEpochError` on stale commits/steps (`late_mutations_refused == 2`) while preserving state at tick `1` and stepping cleanly in `epoch=2`.
