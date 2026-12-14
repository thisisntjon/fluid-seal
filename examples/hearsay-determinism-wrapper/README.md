# Hearsay Read-Only Determinism Wrapper (`examples/hearsay-determinism-wrapper`)

Proves multi-consumer portability of `fluid-seal` against a second open SSR simulation: **Hearsay** (`https://simoneresearch.com/sim/hearsay/sim.mjs`), read-only and out-of-process with zero mutations or vendored private source.

## What It Verifies (Tamper-Pinned + Knockouts)
- **`FM-001` (Non-vacuous execution):** Plays scripted 3-day games across all 24 official parity seeds (including edge 32-bit seeds `0`, `-1`, `2^31-1`, `2^32-1`, `5000000000`) and verifies non-empty event streams and state deltas.
- **`FM-002` (Deterministic replay equivalence):** Replays every seed independently in Node.js under `safe_subprocess_env()` and verifies bit-exact SHA-256 parity across `witch`, `weather`, `events`, `lies`, `threats`, and `reveal.share`, plus distinct digests across distinct seeds.
- **`FM-004` (Epistemic isolation):** Checks every spoken villager claim across all nights via `Verifier.check()` over real witnessed and unwitnessed secret hexes (`0` omniscient truth leaks).
- **Knockouts (`3/3` killed):** Proves `fm001_inert_loop`, `fm002_drop_prng_on_save`, and `fm004_omniscient_leak` flip `PASS -> FAIL`.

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
