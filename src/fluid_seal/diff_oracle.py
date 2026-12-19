"""Zero-dependency differential parity oracle & strangler-fig rollback router.

Consolidated from `MLAB-ORACLE` (`oracle_gate.py` + `strangler.py`) after MusicLab
PRs #4 (`4e304500`) and #3 (`2b80cbc5`) merged. Python 3.11+ standard library only.

Provides:
  1. Lossless JSON encoding/decoding preserving `NaN`, `+Inf`, `-Inf`, `-0.0`,
     tuples, and compact `$float_buffer` statistical summaries (`len`, `non_finite`,
     `peak`, `rms`, 64-stride samples).
  2. Strict differential parity comparison (`compare_values`) with configurable
     `abs_tol` / `rel_tol` and exact JSON-path mismatch diagnostics.
  3. Two-run nondeterminism guard (`check_two_run_determinism`) to reject flaky
     baselines before recording a golden differential fixture.
  4. `StranglerRouter` (`auto` | `off` | `strict` | `shadow`) with measured
     `fallback_rate_pct`, `shadow_mismatches`, and instant zero-code rollback.
  5. Minimal stripped subprocess env allowlist (`safe_subprocess_env`) and
     dates-only `ssr-receipt-envelope/v1` helper (`build_ssr_envelope`).
"""
from __future__ import annotations

import datetime as dt
import math
import os
from typing import Any, Callable, Iterable, Sequence

SAFE_ENV_KEYS = frozenset(
    {"SYSTEMROOT", "COMSPEC", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "HOME", "USERPROFILE"}
)


def safe_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal subprocess environment stripped of API keys and cloud tokens."""
    env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV_KEYS}
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def encode_value(val: Any) -> Any:
    """Losslessly encode Python values (preserving NaN, +/-Inf, -0.0, tuples) for JSON."""
    if isinstance(val, bool) or val is None or isinstance(val, (int, str)):
        return val
    if isinstance(val, float):
        if math.isnan(val):
            return {"$float": "NaN"}
        if math.isinf(val):
            return {"$float": "Infinity" if val > 0 else "-Infinity"}
        if val == 0.0 and math.copysign(1.0, val) < 0:
            return {"$float": "-0.0"}
        return val
    if isinstance(val, tuple):
        return {"$tuple": [encode_value(x) for x in val]}
    if isinstance(val, list):
        return [encode_value(x) for x in val]
    if isinstance(val, dict):
        return {str(k): encode_value(v) for k, v in val.items()}
    raise TypeError(f"Unsupported value type for differential encoding: {type(val).__name__}")


def decode_value(val: Any) -> Any:
    """Decode lossless JSON values back into Python objects."""
    if isinstance(val, list):
        return [decode_value(x) for x in val]
    if isinstance(val, dict):
        keys = list(val.keys())
        if keys == ["$float"]:
            tag = val["$float"]
            if tag == "NaN":
                return float("nan")
            if tag == "Infinity":
                return float("inf")
            if tag == "-Infinity":
                return float("-inf")
            if tag == "-0.0":
                return -0.0
        if keys == ["$tuple"]:
            return tuple(decode_value(x) for x in val["$tuple"])
        return {k: decode_value(v) for k, v in val.items()}
    return val


def summarize_large_output(val: Any, array_limit: int = 128) -> Any:
    """Keep compact values verbatim; summarize large numeric buffers with stats + stride samples."""
    if isinstance(val, tuple):
        return {"$tuple": [summarize_large_output(x, array_limit) for x in val]}
    if (
        isinstance(val, list)
        and len(val) > array_limit
        and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in val)
    ):
        n = len(val)
        floats = [float(x) for x in val]
        finite = [x for x in floats if math.isfinite(x)]
        non_finite = n - len(finite)
        peak = max((abs(x) for x in finite), default=0.0)
        rms = math.sqrt(sum(x * x for x in finite) / max(1, len(finite)))
        stride = max(1, n // 64)
        sample_indices = list(range(0, n, stride))[:64]
        if (n - 1) not in sample_indices:
            sample_indices.append(n - 1)
        return {
            "$float_buffer": {
                "len": n,
                "non_finite": non_finite,
                "peak": peak,
                "rms": rms,
                "sample_indices": sample_indices,
                "samples": [encode_value(floats[i]) for i in sample_indices],
            }
        }
    if isinstance(val, list):
        return [summarize_large_output(x, array_limit) for x in val]
    if isinstance(val, dict):
        return {str(k): summarize_large_output(v, array_limit) for k, v in val.items()}
    return encode_value(val)


def _float_equal(a: float, b: float, abs_tol: float, rel_tol: float) -> tuple[bool, float]:
    if math.isnan(a) and math.isnan(b):
        return True, 0.0
    if math.isnan(a) or math.isnan(b):
        return False, float("inf")
    if math.isinf(a) or math.isinf(b):
        return (a == b), (0.0 if a == b else float("inf"))
    diff = abs(a - b)
    limit = max(abs_tol, rel_tol * max(abs(a), abs(b)))
    return diff <= limit, diff


def compare_values(
    expected: Any,
    actual: Any,
    abs_tol: float = 0.0,
    rel_tol: float = 0.0,
    path: str = "$",
) -> tuple[bool, float, str | None]:
    """Compare decoded expected vs actual values. Returns (ok, max_abs_err, mismatch_reason)."""
    if isinstance(expected, dict) and list(expected.keys()) == ["$float_buffer"]:
        if not (isinstance(actual, dict) and list(actual.keys()) == ["$float_buffer"]):
            return False, float("inf"), f"{path}: expected $float_buffer summary, got {type(actual).__name__}"
        eb = expected["$float_buffer"]
        ab = actual["$float_buffer"]
        if eb["len"] != ab["len"] or eb["non_finite"] != ab["non_finite"]:
            return (
                False,
                float("inf"),
                f"{path}: buffer metadata mismatch len=({eb['len']},{ab['len']}) non_finite=({eb['non_finite']},{ab['non_finite']})",
            )
        max_err = 0.0
        for field in ("peak", "rms"):
            ok_f, err_f = _float_equal(float(eb[field]), float(ab[field]), abs_tol, rel_tol)
            max_err = max(max_err, err_f)
            if not ok_f:
                return False, max_err, f"{path}.{field}: {eb[field]} != {ab[field]} (err={err_f})"
        es = [decode_value(x) for x in eb["samples"]]
        as_ = [decode_value(x) for x in ab["samples"]]
        if len(es) != len(as_):
            return False, float("inf"), f"{path}.samples: length {len(es)} != {len(as_)}"
        for idx, (ev, av) in enumerate(zip(es, as_)):
            ok_s, err_s = _float_equal(float(ev), float(av), abs_tol, rel_tol)
            max_err = max(max_err, err_s)
            if not ok_s:
                return False, max_err, f"{path}.samples[{idx}]: {ev} != {av} (err={err_s})"
        return True, max_err, None

    if isinstance(expected, bool) or isinstance(actual, bool):
        if type(expected) is not type(actual) or expected != actual:
            return False, float("inf"), f"{path}: bool mismatch {expected!r} != {actual!r}"
        return True, 0.0, None

    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        ok_n, err_n = _float_equal(float(expected), float(actual), abs_tol, rel_tol)
        if not ok_n:
            return False, err_n, f"{path}: numeric mismatch {expected!r} != {actual!r} (err={err_n})"
        return True, err_n, None

    if type(expected) is not type(actual):
        return False, float("inf"), f"{path}: type mismatch {type(expected).__name__} != {type(actual).__name__}"

    if isinstance(expected, (list, tuple)):
        if len(expected) != len(actual):
            return False, float("inf"), f"{path}: sequence length {len(expected)} != {len(actual)}"
        max_err = 0.0
        for idx, (ev, av) in enumerate(zip(expected, actual)):
            ok_i, err_i, reason = compare_values(ev, av, abs_tol, rel_tol, f"{path}[{idx}]")
            max_err = max(max_err, err_i)
            if not ok_i:
                return False, max_err, reason
        return True, max_err, None

    if isinstance(expected, dict):
        if set(expected.keys()) != set(actual.keys()):
            return False, float("inf"), f"{path}: dict keys {sorted(expected.keys())} != {sorted(actual.keys())}"
        max_err = 0.0
        for k in sorted(expected.keys()):
            ok_k, err_k, reason = compare_values(expected[k], actual[k], abs_tol, rel_tol, f"{path}.{k}")
            max_err = max(max_err, err_k)
            if not ok_k:
                return False, max_err, reason
        return True, max_err, None

    if expected != actual:
        return False, float("inf"), f"{path}: value mismatch {expected!r} != {actual!r}"
    return True, 0.0, None


def check_two_run_determinism(
    fn: Callable[..., Any],
    cases: Sequence[tuple[tuple[Any, ...], dict[str, Any]]],
    abs_tol: float = 0.0,
    rel_tol: float = 0.0,
) -> dict[str, Any]:
    """Run `fn` twice per case and verify identical outputs before accepting a golden baseline."""
    flaky: list[dict[str, Any]] = []
    for idx, (args, kwargs) in enumerate(cases):
        r1 = summarize_large_output(fn(*args, **kwargs))
        r2 = summarize_large_output(fn(*args, **kwargs))
        ok, err, reason = compare_values(decode_value(r1), decode_value(r2), abs_tol=abs_tol, rel_tol=rel_tol)
        if not ok:
            flaky.append({"case_index": idx, "max_abs_err": err, "reason": reason})
    return {
        "deterministic": len(flaky) == 0,
        "cases_checked": len(cases),
        "flaky_cases": flaky,
    }


def evaluate_differential_parity(
    reference_fn: Callable[..., Any],
    candidate_fn: Callable[..., Any],
    cases: Sequence[tuple[tuple[Any, ...], dict[str, Any]]],
    abs_tol: float = 0.0,
    rel_tol: float = 0.0,
) -> dict[str, Any]:
    """Compare a candidate implementation against a reference implementation over all cases."""
    mismatches: list[dict[str, Any]] = []
    max_err = 0.0
    for idx, (args, kwargs) in enumerate(cases):
        exp = decode_value(summarize_large_output(reference_fn(*args, **kwargs)))
        act = decode_value(summarize_large_output(candidate_fn(*args, **kwargs)))
        ok, err, reason = compare_values(exp, act, abs_tol=abs_tol, rel_tol=rel_tol)
        if math.isfinite(err):
            max_err = max(max_err, err)
        if not ok:
            mismatches.append({"case_index": idx, "reason": reason})
    return {
        "verdict": "PASS" if not mismatches else "FAIL",
        "cases_checked": len(cases),
        "mismatches": mismatches,
        "max_abs_err": max_err,
    }


class FallbackRequested(Exception):
    """Raised by an accelerated candidate to safely fall back to the original implementation."""


class StranglerRouter:
    """Strangler-fig router tracking fallback rate, shadow mismatches, and zero-code rollback.

    Modes via env var (default `auto`):
      - `auto`   : call accelerated; fall back to original on `FallbackRequested`
      - `off`    : force original (instant zero-code rollback)
      - `strict` : force accelerated and re-raise `FallbackRequested` (CI enforcement)
      - `shadow` : return original output while running accelerated and counting mismatches
    """

    def __init__(
        self,
        name: str,
        original: Callable[..., Any],
        accelerated: Callable[..., Any],
        env_var: str = "FLUID_STRANGLER_MODE",
        abs_tol: float = 0.0,
        rel_tol: float = 0.0,
    ) -> None:
        self.name = name
        self.original = original
        self.accelerated = accelerated
        self.env_var = env_var
        self.abs_tol = abs_tol
        self.rel_tol = rel_tol
        self.accel_hits = 0
        self.fallbacks = 0
        self.shadow_mismatches = 0
        self.shadow_errors = 0

    @property
    def mode(self) -> str:
        return os.environ.get(self.env_var, "auto").strip().lower()

    @property
    def total_calls(self) -> int:
        return self.accel_hits + self.fallbacks

    @property
    def fallback_rate_pct(self) -> float:
        if self.total_calls == 0:
            return 0.0
        return round(100.0 * self.fallbacks / self.total_calls, 2)

    def stats(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode,
            "accel_hits": self.accel_hits,
            "fallbacks": self.fallbacks,
            "total_calls": self.total_calls,
            "fallback_rate_pct": self.fallback_rate_pct,
            "shadow_mismatches": self.shadow_mismatches,
            "shadow_errors": self.shadow_errors,
        }

    def reset_stats(self) -> None:
        self.accel_hits = 0
        self.fallbacks = 0
        self.shadow_mismatches = 0
        self.shadow_errors = 0
        self.shadow_errors = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        m = self.mode
        if m == "off":
            self.fallbacks += 1
            return self.original(*args, **kwargs)
        if m == "shadow":
            orig_out = self.original(*args, **kwargs)
            try:
                accel_out = self.accelerated(*args, **kwargs)
                ok, _, _ = compare_values(
                    decode_value(summarize_large_output(orig_out)),
                    decode_value(summarize_large_output(accel_out)),
                    abs_tol=self.abs_tol,
                    rel_tol=self.rel_tol,
                )
                if not ok:
                    self.shadow_mismatches += 1
                self.accel_hits += 1
            except FallbackRequested:
                self.fallbacks += 1
            except Exception:  # noqa: BLE001
                self.shadow_errors += 1
            return orig_out
        try:
            out = self.accelerated(*args, **kwargs)
            self.accel_hits += 1
            return out
        except FallbackRequested:
            if m == "strict":
                raise
            self.fallbacks += 1
            return self.original(*args, **kwargs)


def build_ssr_envelope(
    *,
    tool: str,
    oracle_sha256: str,
    subject_name: str,
    subject_rev: str,
    verdict: str,
    verified_date: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a dates-only `ssr-receipt-envelope/v1` header compatible with `ssr-verify`."""
    if verdict not in ("PASS", "FAIL", "INCONCLUSIVE"):
        raise ValueError(f"unsupported verdict {verdict!r}")
    date_str = verified_date or dt.date.today().isoformat()
    if len(date_str) != 10 or date_str[4] != "-" or date_str[7] != "-":
        raise ValueError(f"verified_date must be YYYY-MM-DD (dates-only), got {date_str!r}")
    out: dict[str, Any] = {
        "envelope_schema": "ssr-receipt-envelope/v1",
        "tool": tool,
        "oracle_sha256": oracle_sha256,
        "subject": {"name": subject_name, "rev": subject_rev},
        "verified_date": date_str,
        "verdict": verdict,
    }
    if extra:
        out.update(extra)
    return out
