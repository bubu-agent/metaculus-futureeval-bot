"""Test riset (orchestrator + agen) — tanpa API key, tanpa network.

Provider nyata di-stub: tidak ada HTTP keluar dari test ini.
"""

import asyncio
import unittest

from research.agent import BoundedResearchAgent, run_python_sandboxed
from research.orchestrator import (
    ResearchOrchestrator,
    demote_inner_headings,
)
from research.providers import ProviderResult


async def _fake_market(question_text: str) -> ProviderResult:
    return ProviderResult(
        name="market_snapshot", status="ok",
        text="- Polymarket: contoh | prices=[0.6, 0.4]",
        latency_seconds=0.1,
    )


async def _fake_failing(question_text: str) -> ProviderResult:
    return ProviderResult(
        name="asknews", status="error", text="AskNews gagal: 429",
        latency_seconds=0.1,
    )


async def _fake_resolution(urls: list) -> ProviderResult:
    return ProviderResult(
        name="resolution_source", status="ok",
        text="### https://example.com/resolusi\nKriteria resolusi di sini.",
        latency_seconds=0.1,
    )


class TestOrchestrator(unittest.TestCase):
    def test_parallel_fanout_and_bundle(self):
        import research.providers as providers

        orig = dict(providers.PROVIDER_FUNCS)
        providers.PROVIDER_FUNCS["market_snapshot"] = _fake_market
        providers.PROVIDER_FUNCS["resolution_source"] = _fake_resolution
        try:
            orch = ResearchOrchestrator(
                provider_names=("market_snapshot", "resolution_source")
            )
            bundle = asyncio.run(
                orch.run_research(
                    "Will X happen?",
                    background_info="Lihat https://example.com/resolusi",
                )
            )
        finally:
            providers.PROVIDER_FUNCS.update(orig)
        self.assertIn("## Prediction market", bundle.text)
        self.assertIn("## Sumber resolusi", bundle.text)
        self.assertIn("Polymarket", bundle.text)
        self.assertEqual(bundle.providers_ok, ["market_snapshot", "resolution_source"])
        self.assertEqual(bundle.providers_failed, [])
        # Diagnostik TIDAK masuk ke teks forecaster.
        self.assertNotIn("diagnostics", bundle.text.lower())
        self.assertIn("market_snapshot: ok", bundle.diagnostics)

    def test_one_provider_failing_does_not_kill_research(self):
        import research.providers as providers

        orig = dict(providers.PROVIDER_FUNCS)
        providers.PROVIDER_FUNCS["market_snapshot"] = _fake_market
        providers.PROVIDER_FUNCS["asknews"] = _fake_failing
        try:
            orch = ResearchOrchestrator(
                provider_names=("market_snapshot", "asknews")
            )
            bundle = asyncio.run(orch.run_research("Will X happen?"))
        finally:
            providers.PROVIDER_FUNCS.update(orig)
        self.assertIn("Polymarket", bundle.text)
        self.assertEqual(orch.provider_failure_count, 1)
        self.assertEqual(bundle.providers_failed, ["asknews"])

    def test_unknown_provider_skipped(self):
        orch = ResearchOrchestrator(provider_names=("provider-tidak-ada",))
        bundle = asyncio.run(orch.run_research("Will X happen?"))
        self.assertEqual(bundle.provider_results[0].status, "skipped")

    def test_fast_path_drops_native_search(self):
        import research.providers as providers

        seen = []

        async def _fake_native(question_text: str) -> ProviderResult:
            seen.append("native_search")
            return ProviderResult(name="native_search", status="ok", text="x")

        orig = dict(providers.PROVIDER_FUNCS)
        providers.PROVIDER_FUNCS["native_search"] = _fake_native
        providers.PROVIDER_FUNCS["market_snapshot"] = _fake_market
        try:
            orch = ResearchOrchestrator(
                provider_names=("market_snapshot", "native_search"),
                fast_path=True,
            )
            asyncio.run(orch.run_research("Will X happen?"))
        finally:
            providers.PROVIDER_FUNCS.update(orig)
        self.assertEqual(seen, [])  # native_search dibuang di jalur cepat

    def test_demote_inner_headings(self):
        text = "# Judul\n\n## Sub\n\nIsi."
        out = demote_inner_headings(text)
        self.assertTrue(out.startswith("### Judul"))
        self.assertIn("#### Sub", out)


class TestPythonSandbox(unittest.TestCase):
    def test_basic_math(self):
        out = run_python_sandboxed("print(0.3 * 0.7)\nprint(sum([1, 2, 3]))")
        self.assertIn("0.21", out)
        self.assertIn("6", out)

    def test_math_module_allowed(self):
        out = run_python_sandboxed("import math\nprint(math.sqrt(16))")
        self.assertIn("4.0", out)

    def test_import_os_blocked(self):
        out = run_python_sandboxed("import os\nprint(os.listdir('.'))")
        self.assertIn("dilarang", out)

    def test_open_blocked(self):
        out = run_python_sandboxed("print(open('/etc/passwd').read())")
        self.assertIn("dilarang", out)

    def test_eval_blocked(self):
        out = run_python_sandboxed("print(eval('1+1'))")
        self.assertIn("dilarang", out)

    def test_syntax_error_reported(self):
        out = run_python_sandboxed("print(1 +")
        self.assertIn("Python error", out)


class TestBoundedAgent(unittest.TestCase):
    def test_no_llm_does_not_run(self):
        agent = BoundedResearchAgent(max_tool_calls=5, llm_call=None)
        trace = asyncio.run(agent.research("Q?", "bundle"))
        self.assertEqual(trace.stopped_reason, "no_llm")
        self.assertEqual(trace.tool_calls, [])

    def test_answers_without_tools(self):
        async def fake_llm(messages):
            return "TEMUAN: base rate 40%, tren naik. Sumber: data historis."

        agent = BoundedResearchAgent(max_tool_calls=5, llm_call=fake_llm)
        trace = asyncio.run(agent.research("Q?", "bundle"))
        self.assertEqual(trace.stopped_reason, "answered")
        self.assertIn("base rate", trace.final_answer)
        self.assertEqual(trace.tool_calls, [])

    def test_tool_cap_stops_loop(self):
        async def fake_llm(messages):
            return "[[TOOL:run_python]] print(1 + 1) [[/TOOL]]"

        agent = BoundedResearchAgent(max_tool_calls=2, llm_call=fake_llm)
        trace = asyncio.run(agent.research("Q?", "bundle"))
        self.assertEqual(trace.stopped_reason, "tool_cap")
        self.assertEqual(len(trace.tool_calls), 2)
        self.assertEqual(trace.tool_outputs, ["2", "2"])

    def test_search_web_without_key_reports_unavailable(self):
        async def fake_llm(messages):
            if len(messages) <= 2:
                return "[[TOOL:search_web]] kata kunci [[/TOOL]]"
            return "TEMUAN: selesai."

        agent = BoundedResearchAgent(max_tool_calls=5, llm_call=fake_llm)
        trace = asyncio.run(agent.research("Q?", "bundle"))
        self.assertEqual(trace.stopped_reason, "answered")
        self.assertIn("tidak tersedia", trace.tool_outputs[0])


if __name__ == "__main__":
    unittest.main()
