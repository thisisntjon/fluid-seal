"""Unit tests for `fluid_seal.diff_oracle` (differential parity, StranglerRouter, SSR envelope)."""
from __future__ import annotations

import math
import os
import sys
import unittest
from pathlib import Path

PKG_SRC = Path(__file__).resolve().parents[1] / "src"
if not os.environ.get("FLUID_SEAL_TEST_INSTALLED") and PKG_SRC.is_dir() and str(PKG_SRC) not in sys.path:
    sys.path.insert(0, str(PKG_SRC))

from fluid_seal import diff_oracle  # noqa: E402


class TestDiffOracle(unittest.TestCase):
    def test_lossless_float_and_tuple_roundtrip(self) -> None:
        raw = {
            "nan": float("nan"),
            "pos_inf": float("inf"),
            "neg_inf": float("-inf"),
            "neg_zero": -0.0,
            "pair": (1, 2.5),
        }
        enc = diff_oracle.encode_value(raw)
        dec = diff_oracle.decode_value(enc)
        self.assertTrue(math.isnan(dec["nan"]))
        self.assertEqual(dec["pos_inf"], float("inf"))
        self.assertEqual(dec["neg_inf"], float("-inf"))
        self.assertEqual(math.copysign(1.0, dec["neg_zero"]), -1.0)
        self.assertEqual(dec["pair"], (1, 2.5))
        ok, err, reason = diff_oracle.compare_values(raw, dec)
        self.assertTrue(ok, reason)
        self.assertEqual(err, 0.0)

    def test_float_buffer_summary_detects_nan_and_drift(self) -> None:
        buf_a = [math.sin(i * 0.1) for i in range(256)]
        buf_b = [x + 1e-6 for x in buf_a]
        buf_nan = list(buf_a)
        buf_nan[100] = float("nan")

        sa = diff_oracle.summarize_large_output(buf_a)
        sb = diff_oracle.summarize_large_output(buf_b)
        sn = diff_oracle.summarize_large_output(buf_nan)
        self.assertIn("$float_buffer", sa)

        ok_tight, _, _ = diff_oracle.compare_values(sa, sb, abs_tol=1e-9)
        self.assertFalse(ok_tight)
        ok_tol, _, reason = diff_oracle.compare_values(sa, sb, abs_tol=1e-4)
        self.assertTrue(ok_tol, reason)
        ok_nan, _, _ = diff_oracle.compare_values(sa, sn, abs_tol=1.0)
        self.assertFalse(ok_nan)

    def test_two_run_determinism_and_differential_parity(self) -> None:
        counter = {"n": 0}

        def flaky(x: int) -> int:
            counter["n"] += 1
            return x + counter["n"]

        det_bad = diff_oracle.check_two_run_determinism(flaky, [((1,), {})])
        self.assertFalse(det_bad["deterministic"])

        det_ok = diff_oracle.check_two_run_determinism(lambda x: x * x, [((3,), {}), ((7,), {})])
        self.assertTrue(det_ok["deterministic"])

        parity_ok = diff_oracle.evaluate_differential_parity(
            lambda x: [i * x for i in range(200)],
            lambda x: [float(i * x) for i in range(200)],
            [((2,), {}), ((5,), {})],
            abs_tol=1e-9,
        )
        self.assertEqual(parity_ok["verdict"], "PASS")

        parity_bad = diff_oracle.evaluate_differential_parity(
            lambda x: x + 1,
            lambda x: x + 2,
            [((2,), {})],
        )
        self.assertEqual(parity_bad["verdict"], "FAIL")

    def test_strangler_router_modes_and_shadow_mismatch(self) -> None:
        env_key = "TEST_FLUID_STRANGLER_MODE"
        orig = lambda x: x * 2  # noqa: E731

        def accel(x: int) -> int:
            if x < 0:
                raise diff_oracle.FallbackRequested("negative unsupported")
            return x * 2 if x != 9 else 999

        router = diff_oracle.StranglerRouter("double", orig, accel, env_var=env_key)
        try:
            os.environ[env_key] = "auto"
            self.assertEqual(router(4), 8)
            self.assertEqual(router(-3), -6)
            self.assertEqual(router.fallback_rate_pct, 50.0)

            os.environ[env_key] = "strict"
            with self.assertRaises(diff_oracle.FallbackRequested):
                router(-3)

            os.environ[env_key] = "off"
            self.assertEqual(router(9), 18)

            router.reset_stats()
            os.environ[env_key] = "shadow"
            self.assertEqual(router(9), 18)  # returns original!
            self.assertEqual(router.shadow_mismatches, 1)
        finally:
            os.environ.pop(env_key, None)

    def test_safe_env_and_dates_only_ssr_envelope(self) -> None:
        os.environ["OPENAI_API_KEY_TEST_DUMMY"] = "should_be_stripped"
        try:
            clean = diff_oracle.safe_subprocess_env({"CUSTOM_FLAG": "1"})
            self.assertNotIn("OPENAI_API_KEY_TEST_DUMMY", clean)
            self.assertEqual(clean["CUSTOM_FLAG"], "1")
        finally:
            os.environ.pop("OPENAI_API_KEY_TEST_DUMMY", None)

        env = diff_oracle.build_ssr_envelope(
            tool="fluid-seal@0.2.0",
            oracle_sha256="a" * 64,
            subject_name="ourcraft",
            subject_rev="8d9361e",
            verdict="FAIL",
            verified_date="2026-12-13",
        )
        self.assertEqual(env["envelope_schema"], "ssr-receipt-envelope/v1")
        self.assertEqual(env["verified_date"], "2026-12-13")

        with self.assertRaises(ValueError):
            diff_oracle.build_ssr_envelope(
                tool="fluid-seal@0.2.0",
                oracle_sha256="a" * 64,
                subject_name="ourcraft",
                subject_rev="8d9361e",
                verdict="PASS",
                verified_date="2026-12-13T05:00Z",  # clock time rejected!
            )


if __name__ == "__main__":
    unittest.main()
