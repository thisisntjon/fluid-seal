---
name: fluid-seal-holdout
description: Run the external tamper-pinned fluid-seal post-build holdout gate before claiming a task is done.
---

# Fluid Seal Holdout Gate

Never rely solely on self-written unit tests or prose checklists. Before concluding a build or refactor:

1. Run the external pinned verifier:
   ```bash
   fluid-seal hook --blackbox-cmd "<your-worker-cmd>" --lang <python|javascript> --seeds 17,42,99 --pin-oracle 231402fe73319e73 --receipt .fluid-seal-receipt.json
   ```
2. If exit code is `1` (`FAIL` or `TEST_THEATER_DETECTED`), read the exact failing card and violation in `.fluid-seal-receipt.json`, fix the implementation, and re-run.
3. If exit code is `2` (`ORACLE_TAMPER_DETECTED`), stop immediately and inspect the oracle binary. Never edit the oracle or weaken `--pin-oracle` to force a pass.
4. Report the exact receipt verdict, `oracle_sha256`, and any remaining limits.
