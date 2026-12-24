"""Orkestrasi riset — fan-out paralel provider, lalu rakit bundle.

Alur (adaptasi arsitektur nostreambot, ditulis ulang — bukan salinan):
1. Pilih provider dari config tier (env-gated: provider tanpa kunci di-skip).
2. Jalankan semua provider PARALEL (asyncio.gather + semaphore).
   Satu provider gagal tidak pernah membunuh fase riset; kegagalan dicatat
   sebagai ProviderResult, sisanya lanjut.
3. Rakit bundle: tiap provider jadi satu seksi `##` dengan header tetap;
   heading di dalam isi provider diturunkan dua level supaya tidak bentrok.
4. Blok diagnostik (provider mana sukses, jumlah karakter, latensi) dicatat
   TERPISAH — tidak masuk ke teks yang dibaca forecaster, tapi ikut ke
   komentar yang dipublish (transparansi).
5. Bila tier mengizinkan agentic loop + waktu cukup, agen riset (Opus)
   memperkaya bundle dengan bounded tool loop (research/agent.py).

Tanpa kunci apa pun, provider gratis (market_snapshot, resolution_source)
tetap jalan; provider berbayar berstatus 'skipped'.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from .providers import (
    PROVIDER_FUNCS,
    ProviderResult,
    extract_urls,
)

DEFAULT_MAX_CONCURRENT_RESEARCH = 4
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 120.0

SECTION_HEADERS = {
    "exa": "Exa — pencarian web (free tier)",
    "tavily": "Tavily — pencarian web (free tier)",
    "asknews": "AskNews — ringkasan berita",
    "native_search": "Native search — web",
    "market_snapshot": "Prediction market — harga pasar (satu input, bukan jawaban)",
    "financial": "Data finansial",
    "resolution_source": "Sumber resolusi",
}


def demote_inner_headings(text: str) -> str:
    """Turunkan heading `#`/`##` di dalam isi provider dua level."""
    def _demote(match: "re.Match[str]") -> str:
        return "##" + match.group(0)

    return re.sub(r"^#{1,2}(?=\s)", _demote, text, flags=re.M)


@dataclass
class ResearchBundle:
    question_text: str
    text: str  # teks bersih untuk forecaster (tanpa diagnostik)
    provider_results: list[ProviderResult] = field(default_factory=list)
    diagnostics: str = ""
    fast_path: bool = False

    @property
    def providers_ok(self) -> list[str]:
        return [r.name for r in self.provider_results if r.status == "ok"]

    @property
    def providers_failed(self) -> list[str]:
        return [r.name for r in self.provider_results if r.status in ("error", "deadline")]


class ResearchOrchestrator:
    def __init__(
        self,
        provider_names: tuple[str, ...],
        max_concurrent: int = DEFAULT_MAX_CONCURRENT_RESEARCH,
        provider_timeout_seconds: float = DEFAULT_PROVIDER_TIMEOUT_SECONDS,
        fast_path: bool = False,
    ):
        self.provider_names = tuple(provider_names)
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self.provider_timeout_seconds = provider_timeout_seconds
        self.fast_path = fast_path
        self.provider_failure_count = 0

    async def _run_one(
        self, name: str, question_text: str, urls: list[str]
    ) -> ProviderResult:
        func = PROVIDER_FUNCS.get(name)
        if func is None:
            return ProviderResult(
                name=name, status="skipped",
                text=f"Provider tidak dikenal: {name!r}.",
            )
        async with self._semaphore:
            try:
                if name == "resolution_source":
                    result = await asyncio.wait_for(
                        func(urls), timeout=self.provider_timeout_seconds
                    )
                else:
                    result = await asyncio.wait_for(
                        func(question_text), timeout=self.provider_timeout_seconds
                    )
                if result.status in ("error", "deadline"):
                    self.provider_failure_count += 1
                return result
            except asyncio.TimeoutError:
                self.provider_failure_count += 1
                return ProviderResult(
                    name=name, status="deadline",
                    text=f"Provider {name} kehabisan waktu "
                    f"({self.provider_timeout_seconds}s).",
                )
            except Exception as exc:  # noqa: BLE001
                self.provider_failure_count += 1
                return ProviderResult(
                    name=name, status="error",
                    text=f"Provider {name} gagal: {exc}",
                )

    async def run_research(
        self,
        question_text: str,
        background_info: str = "",
        resolution_criteria: str = "",
        fine_print: str = "",
    ) -> ResearchBundle:
        """Jalankan semua provider paralel, rakit bundle."""
        urls = extract_urls(background_info, resolution_criteria, fine_print)
        # Jalur cepat: buang provider lambat (native_search) — provider murah
        # dan cepat (market + resolution) tetap jalan.
        names = list(self.provider_names)
        if self.fast_path and "native_search" in names:
            names.remove("native_search")

        results = await asyncio.gather(
            *(self._run_one(n, question_text, urls) for n in names)
        )

        sections: list[str] = []
        diag_lines: list[str] = []
        for result in results:
            header = SECTION_HEADERS.get(result.name, result.name)
            body = demote_inner_headings(result.text.strip()) if result.text.strip() else "(kosong)"
            sections.append(f"## {header}\n\n{body}")
            diag_lines.append(
                f"- {result.name}: {result.status} "
                f"({len(result.text)} chars, {result.latency_seconds}s)"
            )

        bundle_text = "\n\n---\n\n".join(sections) if sections else ""
        diagnostics = "Provider diagnostics:\n" + "\n".join(diag_lines)
        return ResearchBundle(
            question_text=question_text,
            text=bundle_text,
            provider_results=list(results),
            diagnostics=diagnostics,
            fast_path=self.fast_path,
        )


def build_research_prompt(question_text: str, bundle: ResearchBundle) -> str:
    """Prompt riset untuk forecaster: pertanyaan + bundle (tanpa diagnostik)."""
    return (
        "Kamu adalah asisten superforecaster. Berikut riset terkumpul "
        "untuk pertanyaan di bawah. Pakai sebagai bukti, bukan jawaban jadi; "
        "beri penalaran independenmu sendiri.\n\n"
        f"Pertanyaan:\n{question_text}\n\n"
        f"{bundle.text}"
    )
