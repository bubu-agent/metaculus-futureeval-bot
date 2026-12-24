"""Test komentar penalaran WAJIB — tanpa API key, tanpa network."""

import unittest

from ensemble.comment import (
    CommentError,
    build_private_comment,
    contains_only_community_prediction,
    validate_comment_for_publish,
)


class TestBuildComment(unittest.TestCase):
    def test_basic_comment_has_sections(self):
        text = build_private_comment(
            question_text="Will X happen?",
            question_url="https://www.metaculus.com/questions/1/",
            forecast_summary="Ensemble (1 model): 60.0% Yes.",
            per_model_reasoning=[("gemini-3-flash-lite-free", "Base rate 50%, tren naik.")],
            research_sources=["https://example.com/news"],
        )
        self.assertIn("## Forecast", text)
        self.assertIn("60.0% Yes", text)
        self.assertIn("## Reasoning", text)
        self.assertIn("gemini-3-flash-lite-free", text)
        self.assertIn("Base rate 50%", text)
        self.assertIn("## Research sources", text)
        self.assertIn("https://example.com/news", text)

    def test_no_reasoning_raises(self):
        with self.assertRaises(CommentError):
            build_private_comment(
                question_text="Q?",
                question_url="https://example.com/",
                forecast_summary="50% Yes.",
                per_model_reasoning=[("model-a", "   ")],
            )

    def test_no_forecast_summary_raises(self):
        with self.assertRaises(CommentError):
            build_private_comment(
                question_text="Q?",
                question_url="https://example.com/",
                forecast_summary="",
                per_model_reasoning=[("model-a", "Alasan.")],
            )

    def test_empty_reasoning_entries_skipped(self):
        text = build_private_comment(
            question_text="Q?",
            question_url="https://example.com/",
            forecast_summary="50% Yes.",
            per_model_reasoning=[("model-a", ""), ("model-b", "Alasan B.")],
        )
        self.assertIn("model-b", text)
        self.assertNotIn("model-a", text)

    def test_truncated_to_max_chars(self):
        text = build_private_comment(
            question_text="Q?",
            question_url="https://example.com/",
            forecast_summary="50% Yes.",
            per_model_reasoning=[("model-a", "x" * 5000)],
            max_chars=1000,
        )
        self.assertLessEqual(len(text), 1000)
        self.assertIn("[dipotong]", text)


class TestCommunityPredictionGuard(unittest.TestCase):
    def test_identical_copy_detected(self):
        cp = "Community prediction: 70% Yes berdasarkan polling."
        comment = "## Forecast\n\n70% Yes.\n\n## Reasoning\n\nCommunity prediction: 70% Yes berdasarkan polling."
        self.assertTrue(contains_only_community_prediction(comment, cp))

    def test_independent_reasoning_not_flagged(self):
        cp = "Community prediction: 70% Yes."
        comment = (
            "## Forecast\n\n65% Yes.\n\n## Reasoning\n\n"
            "Base rate historis 55%. Tren terbaru menunjukkan kenaikan "
            "karena tiga rilis data independen. Ketidakpastian tetap tinggi "
            "di ekor atas."
        )
        self.assertFalse(contains_only_community_prediction(comment, cp))

    def test_empty_cp_never_flags(self):
        self.assertFalse(
            contains_only_community_prediction("## Reasoning\n\nAlasan.", "")
        )

    def test_validate_rejects_empty_comment(self):
        with self.assertRaises(CommentError):
            validate_comment_for_publish("")

    def test_validate_rejects_missing_reasoning_section(self):
        with self.assertRaises(CommentError):
            validate_comment_for_publish("## Forecast\n\n50% Yes.")

    def test_validate_accepts_good_comment(self):
        validate_comment_for_publish(
            "## Forecast\n\n60% Yes.\n\n## Reasoning\n\nBase rate + tren."
        )


if __name__ == "__main__":
    unittest.main()
