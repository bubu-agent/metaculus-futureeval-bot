"""Test matematika ensemble — tanpa API key, tanpa network."""

import unittest

from ensemble.math import (
    average_binary,
    average_date_cdf,
    average_multiple_choice,
    average_numeric_cdf,
)


class TestBinary(unittest.TestCase):
    def test_mean(self):
        self.assertAlmostEqual(average_binary([0.6, 0.8]), 0.7)

    def test_single_model(self):
        self.assertAlmostEqual(average_binary([0.42]), 0.42)

    def test_clamped(self):
        self.assertEqual(average_binary([0.0, 0.0]), 0.01)
        self.assertEqual(average_binary([1.0, 1.0]), 0.99)

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            average_binary([])


class TestMultipleChoice(unittest.TestCase):
    def test_mean_and_renormalize(self):
        out = average_multiple_choice([
            {"A": 0.6, "B": 0.4},
            {"A": 0.8, "B": 0.2},
        ])
        self.assertAlmostEqual(out["A"], 0.7)
        self.assertAlmostEqual(out["B"], 0.3)
        self.assertAlmostEqual(sum(out.values()), 1.0)

    def test_renormalizes_when_sum_not_one(self):
        out = average_multiple_choice([
            {"A": 0.5, "B": 0.5},
            {"A": 0.5, "B": 0.3},  # jumlah 0.8 — hasil tetap dinormalisasi
        ])
        self.assertAlmostEqual(sum(out.values()), 1.0)
        self.assertAlmostEqual(out["A"], 0.5 / 0.9)
        self.assertAlmostEqual(out["B"], 0.4 / 0.9)

    def test_mismatched_options_raise(self):
        with self.assertRaises(ValueError):
            average_multiple_choice([{"A": 0.5}, {"A": 0.5, "B": 0.5}])

    def test_all_zero_falls_back_to_uniform(self):
        out = average_multiple_choice([{"A": 0.0, "B": 0.0}])
        self.assertAlmostEqual(out["A"], 0.5)
        self.assertAlmostEqual(out["B"], 0.5)


class TestNumericCdf(unittest.TestCase):
    def test_identical_distributions_unchanged(self):
        dist = {10: 1.0, 20: 2.0, 40: 3.0, 60: 4.0, 80: 5.0, 90: 6.0}
        out = average_numeric_cdf([dist, dist, dist])
        for p, v in dist.items():
            self.assertAlmostEqual(out[p], v, places=6)

    def test_average_of_two_shifted(self):
        a = {10: 0.0, 20: 10.0, 40: 20.0, 60: 30.0, 80: 40.0, 90: 50.0}
        b = {10: 10.0, 20: 20.0, 40: 30.0, 60: 40.0, 80: 50.0, 90: 60.0}
        out = average_numeric_cdf([a, b])
        # Median (P40-P60) rata-rata harus di antara kedua median.
        self.assertGreaterEqual(out[40], 20.0)
        self.assertLessEqual(out[40], 30.0)
        self.assertGreaterEqual(out[60], 30.0)
        self.assertLessEqual(out[60], 40.0)
        # Persentil tetap monoton naik.
        vals = [out[p] for p in (10, 20, 40, 60, 80, 90)]
        self.assertEqual(vals, sorted(vals))

    def test_single_point_agreement(self):
        dist = {10: 5.0, 20: 5.0, 40: 5.0, 60: 5.0, 80: 5.0, 90: 5.0}
        # Distribusi titik tunggal: semua persentil sama — dikembalikan
        # sebagai titik itu (cabang grid < 2 di average_numeric_cdf).
        out = average_numeric_cdf([dist])
        for p in (10, 20, 40, 60, 80, 90):
            self.assertAlmostEqual(out[p], 5.0)

    def test_incomplete_two_point_distribution_completed(self):
        # Hanya 2 titik: persentil yang hilang dilengkapi datar/interpolasi.
        # Tidak crash; ujung-ujung tepat, tengah berada di rentang, monoton.
        out = average_numeric_cdf([{10: 1.0, 20: 2.0}])
        self.assertAlmostEqual(out[10], 1.0)
        self.assertAlmostEqual(out[90], 2.0)
        vals = [out[p] for p in (10, 20, 40, 60, 80, 90)]
        self.assertEqual(vals, sorted(vals))
        for v in vals:
            self.assertGreaterEqual(v, 1.0)
            self.assertLessEqual(v, 2.0)

    def test_different_percentile_set_interpolated(self):
        # LLM mengembalikan set lain (25/50/75), bukan 10/20/40/60/80/90.
        out = average_numeric_cdf([{25: 2.5, 50: 5.0, 75: 7.5}])
        self.assertAlmostEqual(out[10], 2.5)  # ekstrapolasi datar bawah
        self.assertAlmostEqual(out[40], 4.0)  # interpolasi 25->50
        self.assertAlmostEqual(out[60], 6.0)  # interpolasi 50->75
        self.assertAlmostEqual(out[90], 7.5)  # ekstrapolasi datar atas
        vals = [out[p] for p in (10, 20, 40, 60, 80, 90)]
        self.assertEqual(vals, sorted(vals))

    def test_zero_to_one_scale_keys_normalized(self):
        # Parser forecasting_tools mengembalikan kunci skala 0-1.
        out = average_numeric_cdf([{0.1: 1.0, 0.2: 2.0, 0.4: 3.0,
                                    0.6: 4.0, 0.8: 5.0, 0.9: 6.0}])
        for p, v in {10: 1.0, 20: 2.0, 40: 3.0, 60: 4.0, 80: 5.0, 90: 6.0}.items():
            self.assertAlmostEqual(out[p], v, places=6)

    def test_empty_distribution_dropped(self):
        good = {10: 1.0, 20: 2.0, 40: 3.0, 60: 4.0, 80: 5.0, 90: 6.0}
        out = average_numeric_cdf([{}, good])
        for p, v in good.items():
            self.assertAlmostEqual(out[p], v, places=6)

    def test_all_unusable_raises(self):
        with self.assertRaises(ValueError):
            average_numeric_cdf([{}, {10: 1.0}])

    def test_non_monotonic_raises(self):
        with self.assertRaises(ValueError):
            average_numeric_cdf([
                {10: 5.0, 20: 4.0, 40: 3.0, 60: 2.0, 80: 1.0, 90: 0.0}
            ])

    def test_date_cdf_same_math_on_epoch(self):
        a = {10: 1_700_000_000, 20: 1_700_000_100, 40: 1_700_000_200,
             60: 1_700_000_300, 80: 1_700_000_400, 90: 1_700_000_500}
        out = average_date_cdf([a, a])
        for p, v in a.items():
            self.assertAlmostEqual(out[p], v, places=3)


if __name__ == "__main__":
    unittest.main()
