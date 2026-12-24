"""Test wiring gratis tier free — tanpa API key, tanpa network.

Mencakup: ID model di config + rantai fallback, throttle RPM +
penghitung kuota harian, fallback 429/404, wiring comment_is_private,
provider Exa/Tavily (kunci hilang -> skip anggun).
"""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ensemble import fallback as fallback_mod
from ensemble import quota as quota_mod
from ensemble.comment import install_comment_privacy
from ensemble.config import load_config
from ensemble.quota import QuotaTracker, RateLimiter, min_interval_seconds, quota_key

REPO_ROOT = Path(__file__).resolve().parent.parent


class _StatusError(Exception):
    def __init__(self, code, msg=""):
        super().__init__(msg or f"HTTP {code}")
        self.status_code = code


class FakeLlm:
    """LLM palsu: menjawab string, atau melempar error yang ditentukan."""

    def __init__(self, behavior):
        self.behavior = behavior
        self.calls = 0

    async def invoke(self, arg):
        self.calls += 1
        if isinstance(self.behavior, BaseException):
            raise self.behavior
        return self.behavior


def _spec(name, provider, rpd=500, rpm=15, tpd=0, litellm_id=None):
    from ensemble.config import ModelSpec

    return ModelSpec(
        name=name,
        provider=provider,
        litellm_id=litellm_id or f"{provider}/{name}",
        price_in_usd_per_1m_token=0.0,
        price_out_usd_per_1m_token=0.0,
        free_tier=True,
        free_rpm=rpm,
        free_rpd=rpd,
        free_tpd=tpd,
    )


class TestFreeTierConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def test_primary_model_id_verified(self):
        # ID TERVERIFIKASI halaman resmi Google (ai.google.dev, 24 Des 2026).
        # ID lama tanpa versi `gemini-3-flash-lite` TIDAK BOLEH muncul lagi.
        model = self.cfg.model("gemini-3-flash-lite-free")
        self.assertEqual(model.litellm_id, "gemini/gemini-3.5-flash-lite")
        raw = (REPO_ROOT / "config.yaml").read_text()
        self.assertNotIn('"gemini/gemini-3-flash-lite"', raw)
        self.assertNotIn('"gemini/gemini-3-flash"', raw)

    def test_fallback_chain_order(self):
        tier = self.cfg.tier("free")
        self.assertEqual(
            tier.fallback_models,
            [
                "gemini-3-1-flash-lite-free",
                "groq-gpt-oss-120b-free",
                "groq-qwen3-8-27b-free",
                "openrouter-free-router",
                "openrouter-nemotron-3-ultra-free",
                "openrouter-glm-5-3-free",
                "zai-glm-4-7-flash-free",
                "gemini-3-flash-free",
            ],
        )

    def test_all_fallback_models_exist_and_free(self):
        tier = self.cfg.tier("free")
        for name in tier.fallback_models:
            model = self.cfg.model(name)
            self.assertTrue(model.free_tier, name)
            self.assertEqual(model.price_in_usd_per_1m_token, 0.0, name)

    def test_fallback_model_ids_pinned(self):
        self.assertEqual(
            self.cfg.model("gemini-3-1-flash-lite-free").litellm_id,
            "gemini/gemini-3.1-flash-lite",
        )
        self.assertEqual(
            self.cfg.model("openrouter-nemotron-3-ultra-free").litellm_id,
            "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
        )
        self.assertEqual(
            self.cfg.model("openrouter-glm-5-3-free").litellm_id,
            "openrouter/z-ai/glm-5.3:free",
        )
        self.assertEqual(
            self.cfg.model("groq-gpt-oss-120b-free").litellm_id,
            "groq/openai/gpt-oss-120b",
        )

    def test_zai_uses_custom_api_base(self):
        model = self.cfg.model("zai-glm-4-7-flash-free")
        self.assertEqual(model.litellm_id, "openai/glm-4.7-flash")
        self.assertEqual(model.api_base, "https://api.z.ai/api/paas/v4")
        self.assertEqual(model.api_key_env, "ZAI_API_KEY")

    def test_deprecated_flash_replaced_by_3_6(self):
        # gemini-3.5-flash deprecated (halaman resmi) -> pin 3.6-flash.
        self.assertEqual(
            self.cfg.model("gemini-3-flash-free").litellm_id,
            "gemini/gemini-3.6-flash",
        )
        self.assertEqual(
            self.cfg.model("gemini-3-flash").litellm_id,
            "gemini/gemini-3.6-flash",
        )

    def test_free_tier_research_includes_exa_tavily(self):
        tier = self.cfg.tier("free")
        self.assertIn("exa", tier.research.providers)
        self.assertIn("tavily", tier.research.providers)
        self.assertIn("market_snapshot", tier.research.providers)
        self.assertIn("resolution_source", tier.research.providers)

    def test_free_models_carry_structured_limits(self):
        model = self.cfg.model("gemini-3-flash-lite-free")
        self.assertEqual((model.free_rpm, model.free_rpd), (15, 500))
        self.assertEqual(model.quota_reset_tz, "America/Los_Angeles")
        groq = self.cfg.model("groq-gpt-oss-120b-free")
        self.assertEqual((groq.free_rpm, groq.free_rpd, groq.free_tpd), (10, 100, 200000))
        self.assertEqual(groq.quota_reset_tz, "UTC")

    def test_free_tier_cannot_fallback_to_paid_model(self):
        bad = """default_tier: free
models:
  free-a:
    provider: x
    litellm_id: "x/a"
    price_in_usd_per_1m_token: 0.0
    price_out_usd_per_1m_token: 0.0
    free_tier: true
  paid-b:
    provider: x
    litellm_id: "x/b"
    price_in_usd_per_1m_token: 1.0
    price_out_usd_per_1m_token: 1.0
    free_tier: false
tiers:
  free:
    forecasters:
      - role: forecaster
        model: free-a
        temperature: 0.3
    fallback_models: [paid-b]
    cost:
      season_cap_usd: 0.0
"""
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(bad)
            path = f.name
        with self.assertRaises(ValueError):
            load_config(path)


class TestQuota(unittest.TestCase):
    def test_record_and_count(self):
        tracker = QuotaTracker(state_path=None)
        key = quota_key("google", "gemini-3-flash-lite-free")
        self.assertEqual(tracker.count_requests(key), 0)
        tracker.record(key)
        tracker.record(key, tokens=4000)
        self.assertEqual(tracker.count_requests(key), 2)
        self.assertEqual(tracker.count_tokens(key), 4000)

    def test_stop_at_90_percent_of_rpd(self):
        tracker = QuotaTracker(state_path=None)
        key = quota_key("openrouter", "openrouter-free-router")
        self.assertFalse(tracker.is_exhausted(key, rpd=50))
        for _ in range(44):
            tracker.record(key)
        self.assertFalse(tracker.is_exhausted(key, rpd=50))
        tracker.record(key)  # 45 = 90% dari 50
        self.assertTrue(tracker.is_exhausted(key, rpd=50))

    def test_stop_at_90_percent_of_tpd(self):
        tracker = QuotaTracker(state_path=None)
        key = quota_key("groq", "groq-gpt-oss-120b-free")
        for _ in range(44):
            tracker.record(key, tokens=4000)  # 176.000 token
        self.assertFalse(tracker.is_exhausted(key, rpd=100, tpd=200000))
        tracker.record(key, tokens=4000)  # 180.000 = 90% dari 200.000
        self.assertTrue(tracker.is_exhausted(key, rpd=100, tpd=200000))

    def test_mark_exhausted_skips_provider(self):
        tracker = QuotaTracker(state_path=None)
        key = quota_key("google", "gemini-3-flash-lite-free")
        tracker.mark_exhausted(key)
        self.assertTrue(tracker.is_exhausted(key, rpd=500))

    def test_openrouter_models_share_one_quota_key(self):
        self.assertEqual(
            quota_key("openrouter", "openrouter-free-router"),
            quota_key("openrouter", "openrouter-nemotron-3-ultra-free"),
        )
        self.assertNotEqual(
            quota_key("google", "gemini-3-flash-lite-free"),
            quota_key("google", "gemini-3-1-flash-lite-free"),
        )

    def test_state_file_round_trip_and_day_rollover(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quota.json"
            key = quota_key("google", "gemini-3-flash-lite-free")
            tracker = QuotaTracker(state_path=path)
            tracker.record(key)
            self.assertTrue(path.exists())
            # Muat ulang: hitungan bertahan.
            tracker2 = QuotaTracker(state_path=path)
            self.assertEqual(tracker2.count_requests(key), 1)
            # State kemarin -> rollover ke hari ini (hitungan reset).
            data = json.loads(path.read_text())
            data[key]["day"] = "2000-01-01"
            data[key]["requests"] = 499
            path.write_text(json.dumps(data))
            tracker3 = QuotaTracker(state_path=path)
            self.assertEqual(tracker3.count_requests(key), 0)

    def test_min_interval_from_rpm(self):
        self.assertAlmostEqual(min_interval_seconds(15), 4.2, places=1)
        self.assertAlmostEqual(min_interval_seconds(10), 6.2, places=1)
        self.assertEqual(min_interval_seconds(0), 0.0)

    def test_rate_limiter_serializes_burst(self):
        limiter = RateLimiter()
        interval = min_interval_seconds(300)  # 0,4 dtk

        async def _burst():
            start = time.monotonic()
            for _ in range(3):
                await limiter.acquire("google:test", interval)
            return time.monotonic() - start

        elapsed = asyncio.run(_burst())
        # 3 acquire berurutan dengan jeda 0,4 dtk -> >= 0,8 dtk total.
        self.assertGreaterEqual(elapsed, 0.75)
        self.assertLess(elapsed, 3.0)


class TestFallbackChain(unittest.TestCase):
    def _run(self, cands, **kwargs):
        kwargs.setdefault("base_backoff_seconds", 0.0)
        return asyncio.run(
            fallback_mod.invoke_with_fallback(cands, "prompt?", **kwargs)
        )

    def test_primary_429_falls_to_next(self):
        primary = _spec("gemini-3-flash-lite-free", "google")
        fallback = _spec("groq-gpt-oss-120b-free", "groq", rpd=100, rpm=10, tpd=200000)
        tracker = QuotaTracker(state_path=None)
        result, used = self._run(
            [
                (primary, FakeLlm(_StatusError(429, "rate limit exceeded"))),
                (fallback, FakeLlm("jawaban groq")),
            ],
            quota=tracker,
        )
        self.assertEqual(result, "jawaban groq")
        self.assertEqual(used.name, "groq-gpt-oss-120b-free")
        # Provider utama ditandai habis hari ini.
        self.assertTrue(
            tracker.is_exhausted(
                quota_key("google", "gemini-3-flash-lite-free"), rpd=500
            )
        )

    def test_404_model_falls_to_next(self):
        primary = _spec("openrouter-nemotron-3-ultra-free", "openrouter", rpd=50, rpm=20)
        fallback = _spec("groq-gpt-oss-120b-free", "groq", rpd=100, rpm=10, tpd=200000)
        result, used = self._run(
            [
                (primary, FakeLlm(Exception("model not found"))),
                (fallback, FakeLlm("jawaban groq")),
            ]
        )
        self.assertEqual(result, "jawaban groq")
        self.assertEqual(used.name, "groq-gpt-oss-120b-free")

    def test_non_retryable_error_raises_immediately(self):
        primary = _spec("gemini-3-flash-lite-free", "google")
        second = FakeLlm("tidak boleh dipanggil")
        with self.assertRaises(ValueError):
            self._run(
                [
                    (primary, FakeLlm(ValueError("prompt tidak valid"))),
                    (_spec("groq-gpt-oss-120b-free", "groq"), second),
                ]
            )
        self.assertEqual(second.calls, 0)

    def test_all_fail_raises_all_fallbacks_failed(self):
        cands = [
            (_spec("gemini-3-flash-lite-free", "google"), FakeLlm(_StatusError(429))),
            (_spec("groq-gpt-oss-120b-free", "groq"), FakeLlm(_StatusError(503))),
        ]
        with self.assertRaises(fallback_mod.AllFallbacksFailed) as ctx:
            self._run(cands)
        self.assertEqual(
            ctx.exception.tried,
            ["gemini-3-flash-lite-free", "groq-gpt-oss-120b-free"],
        )

    def test_quota_exhausted_provider_skipped_without_call(self):
        tracker = QuotaTracker(state_path=None)
        primary = _spec("gemini-3-flash-lite-free", "google")
        tracker.mark_exhausted(quota_key("google", "gemini-3-flash-lite-free"))
        primary_llm = FakeLlm("tidak boleh dipanggil")
        fallback = _spec("groq-gpt-oss-120b-free", "groq", rpd=100, rpm=10, tpd=200000)
        result, used = self._run(
            [(primary, primary_llm), (fallback, FakeLlm("jawaban groq"))],
            quota=tracker,
        )
        self.assertEqual(result, "jawaban groq")
        self.assertEqual(primary_llm.calls, 0)

    def test_retry_then_fallback_after_one_retry(self):
        # 429 di model utama: retry 1x (masih 429) baru pindah.
        primary_llm = FakeLlm(_StatusError(429))
        fallback = _spec("groq-gpt-oss-120b-free", "groq", rpd=100, rpm=10, tpd=200000)
        result, _ = self._run(
            [
                (_spec("gemini-3-flash-lite-free", "google"), primary_llm),
                (fallback, FakeLlm("ok")),
            ],
            max_retries_per_model=1,
        )
        self.assertEqual(result, "ok")
        self.assertEqual(primary_llm.calls, 2)  # 1 call + 1 retry


class TestCommentPrivacyWiring(unittest.TestCase):
    def _fake_client_class(self):
        calls = []

        class FakeClient:
            def post_question_comment(self, post_id, comment_text,
                                      is_private=True, included_forecast=True):
                calls.append(
                    {"post_id": post_id, "is_private": is_private,
                     "included_forecast": included_forecast}
                )

        return FakeClient, calls

    def test_config_true_is_passed_explicitly(self):
        cls, calls = self._fake_client_class()
        install_comment_privacy(True, client_cls=cls)
        cls().post_question_comment(123, "komentar")
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["is_private"], True)

    def test_config_false_is_passed_explicitly(self):
        cls, calls = self._fake_client_class()
        install_comment_privacy(False, client_cls=cls)
        cls().post_question_comment(123, "komentar")
        self.assertIs(calls[0]["is_private"], False)

    def test_explicit_caller_value_is_respected(self):
        cls, calls = self._fake_client_class()
        install_comment_privacy(True, client_cls=cls)
        cls().post_question_comment(123, "komentar", is_private=False)
        self.assertIs(calls[0]["is_private"], False)

    def test_install_is_idempotent(self):
        cls, calls = self._fake_client_class()
        install_comment_privacy(True, client_cls=cls)
        install_comment_privacy(True, client_cls=cls)  # kedua kali: no-op
        cls().post_question_comment(123, "komentar")
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["is_private"], True)


class TestSearchProviders(unittest.TestCase):
    def test_exa_skipped_without_key(self):
        from research.providers import exa_provider

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EXA_API_KEY", None)
            result = asyncio.run(exa_provider("Will X happen?"))
        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.name, "exa")

    def test_tavily_skipped_without_key(self):
        from research.providers import tavily_provider

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TAVILY_API_KEY", None)
            result = asyncio.run(tavily_provider("Will X happen?"))
        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.name, "tavily")

    def test_exa_parses_results_with_key(self):
        import research.providers as providers

        fake_response = {
            "results": [
                {"title": "Berita A", "url": "https://example.com/a",
                 "text": "Isi berita A."},
                {"title": "Berita B", "url": "https://example.com/b",
                 "text": "Isi berita B."},
            ]
        }
        with mock.patch.dict(os.environ, {"EXA_API_KEY": "kunci-palsu"}):
            with mock.patch.object(
                providers, "_http_post_json", return_value=fake_response
            ) as post:
                result = asyncio.run(providers.exa_provider("Will X happen?"))
        self.assertEqual(result.status, "ok")
        self.assertIn("Berita A", result.text)
        self.assertIn("https://example.com/b", result.text)
        self.assertEqual(post.call_args[0][0], "https://api.exa.ai/search")
        self.assertEqual(post.call_args[0][2]["x-api-key"], "kunci-palsu")

    def test_tavily_parses_results_with_key(self):
        import research.providers as providers

        fake_response = {
            "results": [
                {"title": "Berita T", "url": "https://example.com/t",
                 "content": "Isi berita T."},
            ]
        }
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "kunci-palsu"}):
            with mock.patch.object(
                providers, "_http_post_json", return_value=fake_response
            ) as post:
                result = asyncio.run(providers.tavily_provider("Will X happen?"))
        self.assertEqual(result.status, "ok")
        self.assertIn("Berita T", result.text)
        self.assertEqual(post.call_args[0][0], "https://api.tavily.com/search")

    def test_search_error_does_not_raise(self):
        import research.providers as providers

        with mock.patch.dict(os.environ, {"EXA_API_KEY": "kunci-palsu"}):
            with mock.patch.object(
                providers, "_http_post_json", side_effect=RuntimeError("jaringan mati")
            ):
                result = asyncio.run(providers.exa_provider("Will X happen?"))
        self.assertEqual(result.status, "error")

    def test_providers_registered(self):
        import research.providers as providers

        self.assertIn("exa", providers.PROVIDER_FUNCS)
        self.assertIn("tavily", providers.PROVIDER_FUNCS)


if __name__ == "__main__":
    unittest.main()
