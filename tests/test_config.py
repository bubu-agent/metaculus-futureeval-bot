"""Test loader config — tanpa API key, tanpa network."""

import tempfile
import unittest
from pathlib import Path

from ensemble.config import load_config, validate_config

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestDefaultConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def test_default_tier_is_cheapest(self):
        # Default HARUS tier paling murah (free), bukan Kuat.
        self.assertEqual(self.cfg.default_tier, "free")

    def test_all_four_tiers_exist(self):
        self.assertEqual(
            set(self.cfg.tiers), {"free", "hemat", "tengah", "kuat"}
        )

    def test_kuat_exists_but_disabled(self):
        self.assertFalse(self.cfg.tiers["kuat"].enabled)
        with self.assertRaises(ValueError):
            self.cfg.tier("kuat")

    def test_free_tier_single_cheap_forecaster(self):
        tier = self.cfg.tier("free")
        self.assertEqual(len(tier.forecasters), 1)
        model = self.cfg.model(tier.forecasters[0].model)
        self.assertTrue(model.free_tier)
        self.assertEqual(model.price_in_usd_per_1m_token, 0.0)
        self.assertEqual(model.price_out_usd_per_1m_token, 0.0)

    def test_free_tier_light_research_no_agentic_loop(self):
        tier = self.cfg.tier("free")
        self.assertEqual(tier.research.depth, "light")
        self.assertFalse(tier.research.use_agentic_loop)

    def test_tengah_has_two_forecasters(self):
        tier = self.cfg.tier("tengah")
        self.assertEqual(len(tier.forecasters), 2)

    def test_resolve_forecaster_models(self):
        models = self.cfg.resolve_forecaster_models("hemat")
        self.assertEqual(len(models), 1)
        # gemini-3.5-flash deprecated (halaman resmi, 24 Des 2026) -> 3.6-flash.
        self.assertEqual(models[0].litellm_id, "gemini/gemini-3.6-flash")

    def test_unknown_tier_raises(self):
        with self.assertRaises(ValueError):
            self.cfg.tier("tidak-ada")

    def test_unknown_model_raises(self):
        with self.assertRaises(ValueError):
            self.cfg.model("model-tidak-ada")

    def test_comment_is_private_by_default(self):
        self.assertTrue(self.cfg.comment_is_private)

    def test_compliance_flags_on(self):
        self.assertTrue(self.cfg.community_prediction_as_input_only)
        self.assertTrue(self.cfg.no_manual_forecast_override)
        self.assertTrue(self.cfg.no_rerun_on_dislike)


class TestConfigValidation(unittest.TestCase):
    def test_tier_using_unknown_model_rejected(self):
        bad = """default_tier: free
models:
  a-model:
    provider: x
    litellm_id: "x/a"
    price_in_usd_per_1m_token: 0.0
    price_out_usd_per_1m_token: 0.0
tiers:
  free:
    forecasters:
      - role: forecaster
        model: model-yang-tidak-ada
        temperature: 0.3
    cost:
      season_cap_usd: 0.0
"""
        with tempfile.NamedTemporaryFile(
            "w", suffix=".yaml", delete=False
        ) as f:
            f.write(bad)
            path = f.name
        with self.assertRaises(ValueError):
            load_config(path)

    def test_switching_default_tier_via_file(self):
        # Ganti tier = edit config saja, tanpa ubah kode.
        text = (REPO_ROOT / "config.yaml").read_text()
        switched = text.replace("default_tier: free", "default_tier: hemat")
        with tempfile.NamedTemporaryFile(
            "w", suffix=".yaml", delete=False
        ) as f:
            f.write(switched)
            path = f.name
        cfg = load_config(path)
        self.assertEqual(cfg.default_tier, "hemat")
        self.assertEqual(cfg.tier().name, "hemat")


if __name__ == "__main__":
    unittest.main()
