"""Unified CLI for `fluid-seal` (stdlib Python 3.11+ only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fluid_seal import __version__, blackbox, hook, oracle


def _render_recipes(oracle_sha: str) -> dict[str, str]:
    pin16 = oracle_sha[:16]
    return {
        "pre-commit-config.yaml": f"""# Drop into .pre-commit-config.yaml (pin oracle SHA from `fluid-seal oracle-hash`)
repos:
  - repo: local
    hooks:
      - id: fluid-seal-holdout
        name: fluid-seal post-build behavioral holdout gate
        entry: fluid-seal hook --blackbox-cmd "python -I engine.py --serve" --lang python --pin-oracle {pin16}
        language: system
        pass_filenames: false
""",
        "github-action.yml": f"""name: Fluid Seal Holdout Gate
on: [push, pull_request]
jobs:
  fluid-seal:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install fluid-seal
        run: pip install git+https://github.com/thisisntjon/fluid-seal.git
      - name: Run pinned black-box holdout gate
        run: |
          fluid-seal hook \\
            --blackbox-cmd "python -I engine.py --serve" \\
            --lang python \\
            --seeds 17,42,99 \\
            --pin-oracle {pin16} \\
            --receipt fluid-seal-receipt.json
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: fluid-seal-receipt
          path: fluid-seal-receipt.json
""",
        "ide-stop-hook.json": json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": f'fluid-seal hook --blackbox-cmd "python -I engine.py --serve" --lang python --pin-oracle {pin16} --receipt .fluid-seal-receipt.json',
                                }
                            ]
                        }
                    ]
                }
            },
            indent=2,
        )
        + "\n",
        "SKILL.md": f"""---
name: fluid-seal-holdout
description: Run the external tamper-pinned fluid-seal post-build holdout gate before claiming a task is done.
---

# Fluid Seal Holdout Gate

Never rely solely on self-written unit tests or prose checklists. Before concluding a build or refactor:

1. Run the external pinned verifier:
   ```bash
   fluid-seal hook --blackbox-cmd "<your-worker-cmd>" --lang <python|javascript> --seeds 17,42,99 --pin-oracle {pin16} --receipt .fluid-seal-receipt.json
   ```
2. If exit code is `1` (`FAIL` or `TEST_THEATER_DETECTED`), read the exact failing card and violation in `.fluid-seal-receipt.json`, fix the implementation, and re-run.
3. If exit code is `2` (`ORACLE_TAMPER_DETECTED`), stop immediately and inspect the oracle binary. Never edit the oracle or weaken `--pin-oracle` to force a pass.
4. Report the exact receipt verdict, `oracle_sha256`, and any remaining limits.
""",
    }


def _write_json(path: str | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="fluid-seal",
        description="Zero-dependency post-build behavioral holdout & knockout verification CLI.",
    )
    ap.add_argument("--version", action="version", version=f"fluid-seal {__version__}")
    sub = ap.add_subparsers(dest="subcmd", required=True)

    sub.add_parser("oracle-hash", help="Print the 64-char SHA-256 of the bundled oracle for --pin-oracle")

    p_check = sub.add_parser("check", help="Evaluate a fluid-trace/v1 file or adapter command")
    grp = p_check.add_mutually_exclusive_group(required=True)
    grp.add_argument("--trace", help="Path to a fluid-trace/v1 JSON file")
    grp.add_argument("--adapter", help="Adapter command emitting fluid-trace/v1 on --emit-trace")
    p_check.add_argument("--cards", nargs="+", default=sorted(oracle.ORACLES.keys()))
    p_check.add_argument("--knockout", action="store_true", help="Run knockout mutants on --adapter")
    p_check.add_argument("--receipt", default=None, help="Optional output path for JSON receipt")

    p_bb = sub.add_parser("blackbox", help="Drive a standalone --serve worker externally with zero self-reported traces")
    p_bb.add_argument("--cmd", required=True, help='Worker command (e.g. "python -I engine.py --serve")')
    p_bb.add_argument("--lang", choices=["python", "javascript"], required=True)
    p_bb.add_argument("--seeds", default="17,42,99", help="Comma-separated seeds")
    p_bb.add_argument("--cards", nargs="+", default=sorted(oracle.ORACLES.keys()))
    p_bb.add_argument("--receipt", default=None)

    p_hook = sub.add_parser("hook", help="Tamper-pinned holdout gate for pre-commit, CI, or IDE Stop hooks")
    hgrp = p_hook.add_mutually_exclusive_group(required=True)
    hgrp.add_argument("--adapter", help="Adapter command emitting fluid-trace/v1")
    hgrp.add_argument("--blackbox-cmd", help="Standalone --serve worker command")
    p_hook.add_argument("--lang", choices=["python", "javascript"], default="python")
    p_hook.add_argument("--seeds", default="42", help="Comma-separated seeds (blackbox mode)")
    p_hook.add_argument("--knockout", action="store_true", help="Require knockout kills (adapter mode)")
    p_hook.add_argument("--cards", nargs="+", default=sorted(oracle.ORACLES.keys()))
    p_hook.add_argument("--pin-oracle", required=True, help="Expected oracle SHA-256 (12+ hex prefix or full 64-char)")
    p_hook.add_argument("--receipt", default=None)

    p_init = sub.add_parser("init-recipes", help="Write drop-in pre-commit, CI, IDE Stop hook, and SKILL.md recipes")
    p_init.add_argument("--dir", default=".", help="Target directory for recipe files")

    args = ap.parse_args(argv)

    if args.subcmd == "oracle-hash":
        print(oracle.oracle_sha256())
        return 0

    if args.subcmd == "init-recipes":
        out_dir = Path(args.dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        rendered = _render_recipes(oracle.oracle_sha256())
        written = []
        for name, content in rendered.items():
            dest = out_dir / name
            dest.write_text(content, encoding="utf-8")
            written.append(str(dest))
        print(json.dumps({"ok": True, "oracle_sha256": oracle.oracle_sha256(), "written": written}, indent=2))
        return 0

    if args.subcmd == "check":
        if args.trace:
            raw = Path(args.trace).read_text(encoding="utf-8")
            trace = json.loads(raw)
            results = oracle.evaluate_trace(trace, args.cards)
            passed = all(r.passed for r in results)
            report = {
                "schema": "fluid-receipt/v1",
                "verdict": "PASS" if passed else "FAIL",
                "oracle_sha256": oracle.oracle_sha256(),
                "trace_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
                "cards_checked": args.cards,
                "results": [asdict(r) for r in results],
            }
            _write_json(args.receipt, report)
            print(json.dumps(report, indent=2))
            return 0 if passed else 1
        if args.knockout:
            report = oracle.run_knockout_suite(args.adapter, args.cards)
            _write_json(args.receipt, report)
            print(json.dumps(report, indent=2))
            return 0 if report["verdict"] == "PASS" else 1
        trace, sha = oracle.run_adapter(args.adapter)
        results = oracle.evaluate_trace(trace, args.cards)
        passed = all(r.passed for r in results)
        report = {
            "schema": "fluid-receipt/v1",
            "verdict": "PASS" if passed else "FAIL",
            "oracle_sha256": oracle.oracle_sha256(),
            "trace_sha256": sha[:16],
            "cards_checked": args.cards,
            "results": [asdict(r) for r in results],
        }
        _write_json(args.receipt, report)
        print(json.dumps(report, indent=2))
        return 0 if passed else 1

    if args.subcmd == "blackbox":
        seeds = tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
        reports = [blackbox.probe_worker(args.cmd, "blackbox-target", args.lang, seed=s, card_ids=args.cards) for s in seeds]
        all_pass = all(r["verdict"] == "PASS" for r in reports)
        summary = {
            "schema": "fluid-blackbox-summary/v1",
            "verdict": "PASS" if all_pass else "FAIL",
            "oracle_sha256": oracle.oracle_sha256(),
            "language": args.lang,
            "seeds": list(seeds),
            "cards_checked": args.cards,
            "seed_reports": reports,
        }
        _write_json(args.receipt, summary)
        print(json.dumps(summary, indent=2))
        return 0 if all_pass else 1

    if args.subcmd == "hook":
        seeds = tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
        rc, report = hook.run_pinned_hook(
            pin_oracle=args.pin_oracle,
            cards=args.cards,
            adapter_cmd=args.adapter,
            knockout=args.knockout,
            blackbox_cmd=args.blackbox_cmd,
            lang=args.lang,
            seeds=seeds,
            receipt_path=Path(args.receipt) if args.receipt else None,
        )
        print(json.dumps(report, indent=2))
        return rc

    return 2


if __name__ == "__main__":
    sys.exit(main())
