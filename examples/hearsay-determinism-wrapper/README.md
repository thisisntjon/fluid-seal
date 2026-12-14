# Hearsay Read-Only Determinism Wrapper (`examples/hearsay-determinism-wrapper`)

Proves multi-consumer portability of `fluid-seal` against a second open SSR simulation: **Hearsay** (`https://simoneresearch.com/sim/hearsay/sim.mjs`), read-only and out-of-process with zero mutations or vendored private source.

## What It Verifies (Tamper-Pinned + Knockouts)
- **`FM-001` (Non-vacuous execution):** Plays scripted 3-day games across all 24 official parity seeds (including edge 32-bit seeds `0`, `-1`, `2^31-1`, `2^32-1`, `5000000000`) and verifies non-empty event streams and state deltas.
- **`FM-002` (Real save/reload checkpoint determinism):** Runs Day 0 -> Day 1, serializes the live `Game`, `World`, `_asked` Map, and all four `Rng` states to UTF-8 JSON, restores a completely fresh instance, instruments the restored `Rng.next_u32()` streams to count actual observed post-reload PRNG steps, and verifies bit-exact continuation parity through Day 2 + `accuse()` (plus an independent fresh-run replay cross-check and distinct-seed check).
- **`FM-004` + fail-closed `epistemic_leaks == 0` gate:** Reads direct-observation belief entries (`hops === 0`) from `world.ledgers` over real witnessed and unwitnessed secret hexes, verifies every spoken claim across every villager (including actor and witness speakers) through `Verifier.check()`, and fails closed if any claim fails verification.
- **Knockouts (`3/3` killed):**
  - `fm001_inert_loop`: skips execution (`0` ticks / empty state hash).
  - `fm002_drop_prng_on_save`: drops the 4 saved `Rng` states during JSON checkpoint restore so post-reload continuation diverges.
  - `fm004_omniscient_leak`: corrupts a non-witness villager's `world.ledgers` with a fabricated direct sighting (`hops: 0`) and injects an unverified spoken claim caught by both `world.ledgers` and `Verifier.check()`.

## Run Against Public Hearsay (`sim.mjs`)

```bash
# 1. Fetch public sim.mjs into a temp file (read-only)
curl -fsSL https://simoneresearch.com/sim/hearsay/sim.mjs -o /tmp/hearsay-sim.mjs

# 2. Verify with tamper-pinned fluid-seal hook + 3/3 knockouts
python examples/hearsay-determinism-wrapper/hearsay_seal_adapter.py \
  --sim-module /tmp/hearsay-sim.mjs \
  --verify \
  --receipt examples/hearsay-determinism-wrapper/HEARSAY_DETERMINISM_RECEIPT.json
```

## Offline Self-Test (Zero Network Required)

```bash
python examples/hearsay-determinism-wrapper/hearsay_seal_adapter.py \
  --sim-module examples/hearsay-determinism-wrapper/sample_stub_sim.mjs \
  --seeds 1,2,42 \
  --verify
```
