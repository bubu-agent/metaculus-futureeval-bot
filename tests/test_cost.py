"""Test guardrail biaya + langkah `plan` — tanpa API key, tanpa network."""

import unittest

from ensemble import cost as cost_mod
from ensemble.config import load_config


class TestCostEstimates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()

    def test_free_tier_costs_zero(self):
        tier = self.cfg.tier("free")
        self.assertEqual(cost_mod.estimate_question_cost(self.cfg, tier), 0.0)
        self.assertEqual(cost_mod.estimate_season_cost(self.cfg, tier), 0.0)

    def test_hemat_estimate_within_target_band(self):
        tier = self.cfg.tier("hemat")
        per_q = cost_mod.estimate_question_cost(self.cfg, tier)
        # Target Hemat ~$0,30/pertanyaan; estimasi profil harus seorde itu.
        self.assertGreater(per_q, 0.0)
        self.assertLess(per_q, 1.0)

    def test_kuat_estimate_is_highest(self):
        # Kuat tetap ada sebagai opsi config (tidak aktif) — estimasinya
        # harus yang tertinggi, sesuai jangkar $2,60-$5,00/pertanyaan.
        kuat = self.cfg.tiers["kuat"]
        per_q = cost_mod.estimate_question_cost(self.cfg, kuat)
        self.assertGreaterEqual(per_q, 2.0)
        self.assertLessEqual(per_q, 6.0)
        season = cost_mod.estimate_season_cost(self.cfg, kuat)
        self.assertGreaterEqual(season, 650.0)
        self.assertLessEqual(season, 2000.0)

    def test_tengah_between_hemat_and_kuat(self):
        hemat = cost_mod.estimate_question_cost(self.cfg, self.cfg.tier("hemat"))
        tengah = cost_mod.estimate_question_cost(self.cfg, self.cfg.tier("tengah"))
        kuat = cost_mod.estimate_question_cost(self.cfg, self.cfg.tiers["kuat"])
        self.assertLess(hemat, tengah)
        self.assertLess(tengah, kuat)

    def test_plan_report_free_mentions_zero_and_quota(self):
        report = cost_mod.plan_report(self.cfg, "free")
        self.assertIn("tier: free", report)
        self.assertIn("$0.0000/pertanyaan", report)
        self.assertIn("KUOTA", report)

    def test_plan_report_kuat_warns_when_over_cap(self):
        # Profil Kuat x 325 pertanyaan vs cap $1.600: proyeksi dihitung
        # dari profil token; laporan harus menyebut cap + dalam/tidak.
        report = cost_mod.plan_report(self.cfg, "kuat")
        self.assertIn("Cap musim tier: $1600.00", report)
        self.assertIn("Dalam cap:", report)


class TestCostLedger(unittest.TestCase):
    def test_hard_stop_at_cap(self):
        ledger = cost_mod.CostLedger(season_cap_usd=10.0)
        self.assertFalse(ledger.hard_stop_reached)
        ledger.record(6.0)
        self.assertFalse(ledger.hard_stop_reached)
        ledger.record(4.0)
        self.assertTrue(ledger.hard_stop_reached)
        self.assertEqual(ledger.remaining_usd, 0.0)

    def test_cannot_afford_beyond_cap(self):
        ledger = cost_mod.CostLedger(season_cap_usd=1.0, spent_usd=0.9)
        self.assertFalse(ledger.can_afford_one_more(0.2))
        self.assertTrue(ledger.can_afford_one_more(0.1))

    def test_would_exceed_cap_projection(self):
        ledger = cost_mod.CostLedger(season_cap_usd=100.0, spent_usd=90.0)
        self.assertTrue(ledger.would_exceed_cap(0.5, 30))  # 90 + 15 > 100
        self.assertFalse(ledger.would_exceed_cap(0.2, 30))  # 90 + 6 <= 100

    def test_negative_cost_rejected(self):
        ledger = cost_mod.CostLedger(season_cap_usd=10.0)
        with self.assertRaises(ValueError):
            ledger.record(-1.0)

    def test_free_tier_ledger_zero_cap(self):
        # Tier gratis: cap $0 artinya "tidak ada belanja uang" — hard stop
        # TIDAK menyala selama spent tetap $0 (model gratis berharga $0).
        # Yang membatasi tier gratis adalah kuota request/hari, bukan uang.
        ledger = cost_mod.CostLedger(season_cap_usd=0.0)
        self.assertFalse(ledger.hard_stop_reached)
        self.assertTrue(ledger.can_afford_one_more(0.0))
        self.assertFalse(ledger.can_afford_one_more(0.5))


if __name__ == "__main__":
    unittest.main()
