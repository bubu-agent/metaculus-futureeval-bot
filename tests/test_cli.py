"""Test CLI ensemble_bot.py — langkah `plan` GRATIS jalan tanpa kunci
dan tanpa forecasting-tools; mode dry-run default; --publish tanpa token
ditolak."""

import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(*args, env_extra=None):
    env = dict(**{k: v for k, v in __import__("os").environ.items()})
    env.pop("METACULUS_TOKEN", None)
    env.pop("OPENROUTER_API_KEY", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "ensemble_bot.py"), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
        timeout=60,
    )


class TestPlanMode(unittest.TestCase):
    def test_plan_free_default(self):
        result = _run("--plan")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PLAN", result.stdout)
        self.assertIn("tier: free", result.stdout)
        self.assertIn("$0.0000/pertanyaan", result.stdout)

    def test_plan_hemat(self):
        result = _run("--plan", "--tier", "hemat")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier: hemat", result.stdout)
        self.assertIn("Dalam cap: YA", result.stdout)

    def test_plan_kuat_allowed_for_cost_comparison(self):
        # Plan BOLEH menghitung tier Kuat yang nonaktif (untuk perbandingan
        # biaya) — yang dilarang adalah MENJALANKAN tier itu.
        result = _run("--plan", "--tier", "kuat")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tier: kuat", result.stdout)
        self.assertIn("DIBATALKAN", result.stdout)

    def test_run_kuat_refused(self):
        # Menjalankan tier Kuat (tanpa --plan) harus gagal jelas.
        result = _run("--mode", "test_questions", "--tier", "kuat")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tidak aktif", result.stderr + result.stdout)

    def test_plan_unknown_tier(self):
        result = _run("--plan", "--tier", "sultan")
        self.assertNotEqual(result.returncode, 0)

    def test_publish_without_token_refused(self):
        result = _run("--mode", "test_questions", "--publish")
        self.assertEqual(result.returncode, 2)
        self.assertIn("METACULUS_TOKEN", result.stderr)


class TestCompile(unittest.TestCase):
    def test_all_new_modules_compile(self):
        import py_compile

        for path in [
            "ensemble/__init__.py",
            "ensemble/config.py",
            "ensemble/math.py",
            "ensemble/comment.py",
            "ensemble/gates.py",
            "ensemble/cost.py",
            "research/__init__.py",
            "research/providers.py",
            "research/orchestrator.py",
            "research/agent.py",
            "ensemble_bot.py",
            "ensemble_bot_impl.py",
        ]:
            with self.subTest(path=path):
                py_compile.compile(
                    str(REPO_ROOT / path), doraise=True, quiet=2
                )


if __name__ == "__main__":
    unittest.main()
