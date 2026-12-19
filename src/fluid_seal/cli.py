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


def _render_recipes(oracle_sha: str, tcb_sha: str) -> dict[str, str]:
    pin16 = oracle_sha[:16]
    return {
        "pre-commit-config.yaml": f"""# Drop into .pre-commit-config.yaml (pin full TCB SHA from `fluid-seal tcb-hash`)
repos:
  - repo: local
    hooks:
      - id: fluid-seal-holdout
        name: fluid-seal post-build behavioral holdout gate
        entry: fluid-seal hook --blackbox-cmd "python -I engine.py --serve" --lang python --pin-oracle {pin16} --pin-tcb {tcb_sha}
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
      - name: Install pinned fluid-seal
        run: pip install "fluid-seal=={__version__}"
      - name: Run tamper-pinned black-box holdout gate
        run: |
          fluid-seal hook \\
            --blackbox-cmd "python -I engine.py --serve" \\
            --lang python \\
            --seeds 17,42,99 \\
            --pin-oracle {pin16} \\
            --pin-tcb {tcb_sha} \\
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
                                    "command": (
                                        f'fluid-seal hook --protocol claude-stop '
                                        f'--blackbox-cmd "python -I engine.py --serve" --lang python '
                                        f'--pin-oracle {pin16} --pin-tcb {tcb_sha} '
                                        f'--receipt .fluid-seal-receipt.json'
                                    ),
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
   fluid-seal hook --blackbox-cmd "<your-worker-cmd>" --lang <python|javascript> --seeds 17,42,99 --pin-oracle {pin16} --pin-tcb {tcb_sha} --receipt .fluid-seal-receipt.json
   ```
2. If exit code is `1` (`FAIL` or `TEST_THEATER_DETECTED`), read the exact failing card and violation in `.fluid-seal-receipt.json`, fix the implementation, and re-run.
3. If exit code is `2` (`ORACLE_TAMPER_DETECTED` or `TCB_TAMPER_DETECTED`), stop immediately and inspect the verifier environment. Never edit the oracle or weaken `--pin-tcb` / `--pin-oracle` to force a pass.
4. Report the exact receipt verdict, `tcb_sha256`, `oracle_sha256`, and any remaining limits.
""",
    }


def _write_json(path: str | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _parse_seeds(raw: str) -> tuple[int, ...]:
    parts = [s.strip() for s in raw.split(",") if s.strip()]
    return tuple(int(s) for s in parts)


def _read_hook_stdin() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read().strip()
        if not raw:
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _summarize_failure(report: dict[str, Any]) -> str:
    verdict = str(report.get("verdict", "FAIL"))
    if report.get("error"):
        return f"fluid-seal {verdict}: {report['error']}"
    res = report.get("result")
    if isinstance(res, dict) and res.get("failed_cards"):
        return f"fluid-seal {verdict}: failed cards {res['failed_cards']}"
    sreps = report.get("seed_reports")
    if isinstance(sreps, list):
        failed = sorted({fc["card_id"] for sr in sreps for fc in sr.get("failed_cards", []) if isinstance(fc, dict)})
        if failed:
            return f"fluid-seal {verdict}: failed cards {failed}"
    return f"fluid-seal {verdict}: inspect receipt and fix failing invariants before stopping"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="fluid-seal",
        description="Zero-dependency post-build behavioral holdout & knockout verification CLI.",
    )
    ap.add_argument("--version", action="version", version=f"fluid-seal {__version__}")
    sub = ap.add_subparsers(dest="subcmd", required=True)

    sub.add_parser("oracle-hash", help="Print the 64-char SHA-256 of oracle.py for --pin-oracle")
    sub.add_parser("tcb-hash", help="Print the 64-char LF-normalized SHA-256 of all core verifier modules for --pin-tcb")

    p_demo = sub.add_parser(
        "demo",
        help="Run the built-in 3-stage showcase (green unit tests -> 3 caught regressions -> fixed PASS)",
    )
    p_demo.add_argument("--json", action="store_true", help="Print full JSON receipt only")
    p_demo.add_argument("--receipt", default=None, help="Optional output path for JSON receipt")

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
    p_hook.add_argument("--pin-oracle", default=None, help="Expected oracle.py SHA-256 (12+ hex prefix or full 64-char)")
    p_hook.add_argument("--pin-tcb", default=None, help="Expected full-package TCB SHA-256 (12+ hex prefix or full 64-char)")
    p_hook.add_argument(
        "--protocol",
        choices=["cli", "claude-stop", "cursor-stop"],
        default="cli",
        help="Output/exit-code contract: standard CLI (0/1/2), Claude Code Stop hook (exit 2 blocks + loop guard), or Cursor Stop hook",
    )
    p_hook.add_argument("--max-stop-loops", type=int, default=2, help="Loop guard cap for cursor-stop protocol")
    p_hook.add_argument("--receipt", default=None)

    p_init = sub.add_parser("init-recipes", help="Write drop-in pre-commit, CI, IDE Stop hook, and SKILL.md recipes")
    p_init.add_argument("--dir", default=".", help="Target directory for recipe files")

    args = ap.parse_args(argv)

    if args.subcmd == "oracle-hash":
        print(oracle.oracle_sha256())
        return 0

    if args.subcmd == "tcb-hash":
        print(hook.tcb_sha256())
        return 0

    if args.subcmd == "demo":
        from fluid_seal._demo import run_demo as demo_mod

        demo_argv: list[str] = []
        if args.json:
            demo_argv.append("--json")
        if args.receipt:
            demo_argv.extend(["--receipt", args.receipt])
        return demo_mod.main(demo_argv)

    if args.subcmd == "init-recipes":
        out_dir = Path(args.dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        o_sha = oracle.oracle_sha256()
        t_sha = hook.tcb_sha256()
        rendered = _render_recipes(o_sha, t_sha)
        written = []
        for name, content in rendered.items():
            dest = out_dir / name
            dest.write_text(content, encoding="utf-8")
            written.append(str(dest))
        print(
            json.dumps(
                {"ok": True, "oracle_sha256": o_sha, "tcb_sha256": t_sha, "written": written},
                indent=2,
            )
        )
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
                "tcb_sha256": hook.tcb_sha256(),
                "trace_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
                "cards_checked": args.cards,
                "results": [asdict(r) for r in results],
            }
            _write_json(args.receipt, report)
            print(json.dumps(report, indent=2))
            return 0 if passed else 1
        if args.knockout:
            report = oracle.run_knockout_suite(args.adapter, args.cards)
            report["tcb_sha256"] = hook.tcb_sha256()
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
            "tcb_sha256": hook.tcb_sha256(),
            "trace_sha256": sha[:16],
            "cards_checked": args.cards,
            "results": [asdict(r) for r in results],
        }
        _write_json(args.receipt, report)
        print(json.dumps(report, indent=2))
        return 0 if passed else 1

    if args.subcmd == "blackbox":
        seeds = _parse_seeds(args.seeds)
        if not seeds:
            err_rep = {
                "schema": "fluid-blackbox-summary/v1",
                "verdict": "CONFIG_ERROR",
                "error": "seeds list cannot be empty",
                "oracle_sha256": oracle.oracle_sha256(),
                "tcb_sha256": hook.tcb_sha256(),
            }
            _write_json(args.receipt, err_rep)
            print(json.dumps(err_rep, indent=2))
            return 2
        try:
            reports = [
                blackbox.probe_worker(args.cmd, "blackbox-target", args.lang, seed=s, card_ids=args.cards)
                for s in seeds
            ]
        except Exception as exc:  # noqa: BLE001
            err_rep = {
                "schema": "fluid-blackbox-summary/v1",
                "verdict": "FAIL",
                "error": f"{type(exc).__name__}: {exc}",
                "oracle_sha256": oracle.oracle_sha256(),
                "tcb_sha256": hook.tcb_sha256(),
                "language": args.lang,
                "seeds": list(seeds),
            }
            _write_json(args.receipt, err_rep)
            print(json.dumps(err_rep, indent=2))
            return 1
        all_pass = all(r["verdict"] == "PASS" for r in reports)
        summary = {
            "schema": "fluid-blackbox-summary/v1",
            "verdict": "PASS" if all_pass else "FAIL",
            "oracle_sha256": oracle.oracle_sha256(),
            "tcb_sha256": hook.tcb_sha256(),
            "language": args.lang,
            "seeds": list(seeds),
            "cards_checked": args.cards,
            "seed_reports": reports,
        }
        _write_json(args.receipt, summary)
        print(json.dumps(summary, indent=2))
        return 0 if all_pass else 1

    if args.subcmd == "hook":
        if args.protocol == "claude-stop":
            hook_in = _read_hook_stdin()
            if hook_in.get("stop_hook_active") is True:
                print(json.dumps({"continue": True, "reason": "fluid-seal stop_hook_active loop guard"}))
                return 0
        elif args.protocol == "cursor-stop":
            hook_in = _read_hook_stdin()
            if int(hook_in.get("loop_count", 0)) >= args.max_stop_loops:
                return 0

        seeds = _parse_seeds(args.seeds)
        rc, report = hook.run_pinned_hook(
            pin_oracle=args.pin_oracle,
            pin_tcb=args.pin_tcb,
            cards=args.cards,
            adapter_cmd=args.adapter,
            knockout=args.knockout,
            blackbox_cmd=args.blackbox_cmd,
            lang=args.lang,
            seeds=seeds,
            receipt_path=Path(args.receipt) if args.receipt else None,
        )

        if args.protocol == "claude-stop":
            if rc == 0:
                print(json.dumps(report, indent=2))
                return 0
            reason = _summarize_failure(report)
            print(json.dumps({"decision": "block", "reason": reason}))
            print(reason, file=sys.stderr)
            return 2

        if args.protocol == "cursor-stop":
            if rc == 0:
                return 0
            reason = _summarize_failure(report)
            print(json.dumps({"followup_message": f"{reason}. Fix the failing check and re-run fluid-seal."}))
            return 0

        print(json.dumps(report, indent=2))
        return rc

    return 2


if __name__ == "__main__":
    sys.exit(main())
