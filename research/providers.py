"""Provider riset — tiap provider berdiri sendiri, env-gated, dan gagal aman.

Provider TANPA kunci (jalan di tier gratis):
- market_snapshot   : Polymarket / Manifold / Kalshi / PredictIt (API publik gratis)
- resolution_source : fetch URL sumber resolusi yang disebut di pertanyaan

Provider BUTUH kunci / paket (di-skip diam-diam bila tidak ada — tidak pernah
menghentikan pipeline):
- exa            : Exa free tier $10/bln (EXA_API_KEY)
- tavily         : Tavily gratis 1.000 kredit/bln (TAVILY_API_KEY)
- asknews          : AskNews SDK (ASKNEWS_CLIENT_ID + ASKNEWS_SECRET)
- native_search    : OpenAI / Gemini native web search (OPENAI_API_KEY / GEMINI_API_KEY)
- financial        : yfinance (paket opsional) / FRED (FRED_API_KEY)

Semua HTTP memakai stdlib urllib (tanpa aiohttp). Setiap provider punya
timeout sendiri; satu provider gagal tidak pernah membunuh fase riset.
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

DEFAULT_HTTP_TIMEOUT = 15.0


@dataclass
class ProviderResult:
    name: str
    status: str  # "ok" | "empty" | "skipped" | "error" | "deadline"
    text: str = ""
    details: str = ""
    latency_seconds: float = 0.0


def _http_post_json(
    url: str, payload: dict, headers: dict | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> dict:
    """POST JSON via stdlib urllib (dipakai provider search gratis)."""
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(
        url, data=body, headers=req_headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _http_get_json(url: str, timeout: float = DEFAULT_HTTP_TIMEOUT) -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": "metaculus-futureeval-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _http_get_text(url: str, timeout: float = DEFAULT_HTTP_TIMEOUT) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "metaculus-futureeval-bot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    # Buang tag HTML kasar -> teks.
    raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<style.*?</style>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    return re.sub(r"\s+", " ", raw).strip()


async def _run_sync(fn, *args, **kwargs):
    return await asyncio.to_thread(fn, *args, **kwargs)


def _keywords(question_text: str, limit: int = 6) -> list[str]:
    """Kata kunci kasar dari judul pertanyaan (untuk pencarian market)."""
    stop = {
        "will", "the", "a", "an", "of", "in", "on", "to", "by", "before",
        "after", "is", "are", "be", "or", "and", "what", "how", "when",
        "yang", "akan", "di", "dan", "atau", "apakah",
    }
    words = re.findall(r"[A-Za-z][A-Za-z\-]{3,}", question_text)
    seen: list[str] = []
    for w in words:
        lw = w.lower()
        if lw not in stop and lw not in seen:
            seen.append(lw)
        if len(seen) >= limit:
            break
    return seen


# ---------------------------------------------------------------------------
# Market snapshot — API PUBLIK GRATIS, tanpa kunci.
# Harga prediction market adalah SATU input, bukan jawaban: forecaster tetap
# harus menalar independen (dan TIDAK BOLEH menyalin harga pasar mentah
# sebagai forecast tanpa penalaran — lihat ensemble/comment.py).
# ---------------------------------------------------------------------------

async def market_snapshot_provider(question_text: str) -> ProviderResult:
    """Ringkasan harga dari Polymarket + Manifold (+ Kalshi/PredictIt best-effort)."""
    import time

    start = time.monotonic()
    lines: list[str] = []
    terms = _keywords(question_text)
    query = " ".join(terms[:4]) if terms else question_text[:80]

    # Polymarket Gamma API (publik, tanpa kunci).
    try:
        url = (
            "https://gamma-api.polymarket.com/markets?limit=5&active=true&closed=false&"
            + urllib.parse.urlencode({"tag": query})
        )
        data = await _run_sync(_http_get_json, url)
        if isinstance(data, list):
            for m in data[:5]:
                title = m.get("question") or m.get("title") or ""
                outcomes = m.get("outcomes") or []
                prices = m.get("outcomePrices") or []
                if title:
                    lines.append(f"- Polymarket: {title} | outcomes={outcomes} prices={prices}")
    except Exception as exc:  # noqa: BLE001 — provider gagal aman
        lines.append(f"- Polymarket: tidak tersedia ({exc.__class__.__name__})")

    # Manifold API (publik, tanpa kunci).
    try:
        url = (
            "https://api.manifold.markets/v0/search-markets?"
            + urllib.parse.urlencode({"term": query, "limit": "5"})
        )
        data = await _run_sync(_http_get_json, url)
        if isinstance(data, list):
            for m in data[:5]:
                q = m.get("question", "")
                prob = m.get("probability")
                if q:
                    lines.append(f"- Manifold: {q} | probability={prob}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"- Manifold: tidak tersedia ({exc.__class__.__name__})")

    # Kalshi (publik, tanpa kunci; tanpa pencarian teks — daftar market terbuka).
    try:
        url = "https://api.elections.kalshi.com/trade-api/v2/markets?limit=20&status=open"
        data = await _run_sync(_http_get_json, url)
        markets = data.get("markets", []) if isinstance(data, dict) else []
        hits = [
            m for m in markets
            if any(t.lower() in (m.get("title", "") + m.get("ticker", "")).lower() for t in terms)
        ][:3]
        for m in hits:
            lines.append(
                f"- Kalshi: {m.get('title')} | yes_bid={m.get('yes_bid')} yes_ask={m.get('yes_ask')}"
            )
        if not hits:
            lines.append("- Kalshi: tidak ada market yang cocok kata kunci.")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"- Kalshi: tidak tersedia ({exc.__class__.__name__})")

    text = "\n".join(lines) if lines else ""
    status = "ok" if any("tidak tersedia" not in ln for ln in lines) else "empty"
    return ProviderResult(
        name="market_snapshot",
        status=status,
        text=text,
        details=f"query={query!r}",
        latency_seconds=round(time.monotonic() - start, 2),
    )


# ---------------------------------------------------------------------------
# Resolution source fetcher — fetch URL yang disebut di pertanyaan.
# ---------------------------------------------------------------------------

URL_RE = re.compile(r"https?://[^\s)\"'<>]+")


def extract_urls(*texts: str) -> list[str]:
    urls: list[str] = []
    for text in texts:
        for url in URL_RE.findall(text or ""):
            url = url.rstrip(".,;")
            if url not in urls:
                urls.append(url)
    return urls[:5]


async def resolution_source_provider(urls: list[str]) -> ProviderResult:
    """Ambil teks sumber resolusi (max 5 URL, max ~4000 karakter per URL)."""
    import time

    start = time.monotonic()
    if not urls:
        return ProviderResult(
            name="resolution_source", status="empty",
            text="Tidak ada URL sumber resolusi di pertanyaan.",
            latency_seconds=0.0,
        )
    sections: list[str] = []
    for url in urls:
        try:
            body = await _run_sync(_http_get_text, url)
            sections.append(f"### {url}\n{body[:4000]}")
        except Exception as exc:  # noqa: BLE001
            sections.append(f"### {url}\n(gagal fetch: {exc.__class__.__name__})")
    return ProviderResult(
        name="resolution_source",
        status="ok",
        text="\n\n".join(sections),
        latency_seconds=round(time.monotonic() - start, 2),
    )


# ---------------------------------------------------------------------------
# Exa — free tier $10 kredit/bulan (~2.500 Lite search), TANPA kartu.
# Tavily — gratis 1.000 kredit/bulan, TANPA kartu.
# Keduanya di-skip ANGGUN bila kunci tidak ada (status 'skipped') — riset
# tetap jalan dari market_snapshot + resolution_source. Kunci dibaca dari
# env (GitHub secret di CI): EXA_API_KEY / TAVILY_API_KEY. TIDAK ADA kunci
# yang di-hardcode di sini. Satu search per pertanyaan (hemat kuota).
# ---------------------------------------------------------------------------

async def exa_provider(question_text: str) -> ProviderResult:
    """Pencarian web via Exa (free tier). 1 search/pertanyaan, 5 hasil."""
    import time

    start = time.monotonic()
    api_key = os.environ.get("EXA_API_KEY")
    if not api_key:
        return ProviderResult(
            name="exa", status="skipped",
            text="Exa tidak dikonfigurasi (EXA_API_KEY kosong) — "
            "riset jalan dari provider lain.",
            latency_seconds=0.0,
        )
    try:
        data = await _run_sync(
            _http_post_json,
            "https://api.exa.ai/search",
            {
                "query": question_text[:500],
                "numResults": 5,
                "type": "auto",
                "contents": {"text": {"maxCharacters": 1500}},
            },
            {"x-api-key": api_key},
            30.0,
        )
        lines: list[str] = []
        for r in (data.get("results") or [])[:5]:
            title = r.get("title") or ""
            url = r.get("url") or ""
            snippet = (r.get("text") or r.get("snippet") or "")[:500]
            if title or url:
                lines.append(f"- {title} ({url})\n  {snippet}")
        if not lines:
            return ProviderResult(
                name="exa", status="empty",
                text="Exa tidak mengembalikan hasil.",
                latency_seconds=round(time.monotonic() - start, 2),
            )
        return ProviderResult(
            name="exa", status="ok", text="\n".join(lines),
            latency_seconds=round(time.monotonic() - start, 2),
        )
    except Exception as exc:  # noqa: BLE001 — provider gagal aman
        return ProviderResult(
            name="exa", status="error", text=f"Exa gagal: {exc}",
            latency_seconds=round(time.monotonic() - start, 2),
        )


async def tavily_provider(question_text: str) -> ProviderResult:
    """Pencarian web via Tavily (free 1.000 kredit/bulan). Cadangan Exa."""
    import time

    start = time.monotonic()
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        return ProviderResult(
            name="tavily", status="skipped",
            text="Tavily tidak dikonfigurasi (TAVILY_API_KEY kosong) — "
            "riset jalan dari provider lain.",
            latency_seconds=0.0,
        )
    try:
        data = await _run_sync(
            _http_post_json,
            "https://api.tavily.com/search",
            {
                "api_key": api_key,
                "query": question_text[:500],
                "search_depth": "basic",
                "max_results": 5,
                "include_answer": False,
            },
            None,
            30.0,
        )
        lines: list[str] = []
        for r in (data.get("results") or [])[:5]:
            title = r.get("title") or ""
            url = r.get("url") or ""
            snippet = (r.get("content") or "")[:500]
            if title or url:
                lines.append(f"- {title} ({url})\n  {snippet}")
        if not lines:
            return ProviderResult(
                name="tavily", status="empty",
                text="Tavily tidak mengembalikan hasil.",
                latency_seconds=round(time.monotonic() - start, 2),
            )
        return ProviderResult(
            name="tavily", status="ok", text="\n".join(lines),
            latency_seconds=round(time.monotonic() - start, 2),
        )
    except Exception as exc:  # noqa: BLE001 — provider gagal aman
        return ProviderResult(
            name="tavily", status="error", text=f"Tavily gagal: {exc}",
            latency_seconds=round(time.monotonic() - start, 2),
        )


# ---------------------------------------------------------------------------
# AskNews — BUTUH kredensial (ASKNEWS_CLIENT_ID + ASKNEWS_SECRET).
# Di-skip bila tidak ada; TIDAK ADA pengganti otomatis (ala nostreambot).
# ---------------------------------------------------------------------------

async def asknews_provider(question_text: str) -> ProviderResult:
    """AskNews dual-phase (HOT + HISTORICAL) + ringkasan analis.

    Memakai forecasting-tools AskNewsSearcher bila paket tersedia; bila tidak,
    status 'skipped'. Dipanggil hanya bila kredensial ada.
    """
    import time

    start = time.monotonic()
    if not (os.environ.get("ASKNEWS_CLIENT_ID") and os.environ.get("ASKNEWS_SECRET")):
        return ProviderResult(
            name="asknews", status="skipped",
            text="AskNews tidak dikonfigurasi (ASKNEWS_CLIENT_ID/SECRET kosong).",
            latency_seconds=0.0,
        )
    try:
        from forecasting_tools import AskNewsSearcher

        research = await AskNewsSearcher().call_preconfigured_version(
            "asknews/news-summaries", question_text
        )
        if not research or not research.strip():
            return ProviderResult(
                name="asknews", status="empty",
                text="AskNews mengembalikan teks kosong.",
                latency_seconds=round(time.monotonic() - start, 2),
            )
        return ProviderResult(
            name="asknews", status="ok", text=research.strip(),
            latency_seconds=round(time.monotonic() - start, 2),
        )
    except ImportError:
        return ProviderResult(
            name="asknews", status="skipped",
            text="Paket forecasting-tools tidak terpasang — AskNews tidak bisa jalan.",
            latency_seconds=round(time.monotonic() - start, 2),
        )
    except Exception as exc:  # noqa: BLE001
        return ProviderResult(
            name="asknews", status="error", text=f"AskNews gagal: {exc}",
            latency_seconds=round(time.monotonic() - start, 2),
        )


# ---------------------------------------------------------------------------
# Native search — OpenAI / Gemini grounded search, BUTUH kunci.
# ---------------------------------------------------------------------------

async def native_search_provider(question_text: str) -> ProviderResult:
    """Pencarian web native via OpenAI Responses API (web_search) atau Gemini
    grounding. Di-skip bila tidak ada kunci. Tanpa kunci, provider ini kosong
    — riset tetap jalan dari provider lain."""
    import time

    start = time.monotonic()
    openai_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENROUTER_API_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not openai_key and not gemini_key:
        return ProviderResult(
            name="native_search", status="skipped",
            text="Native search tidak dikonfigurasi (tidak ada OPENAI/GEMINI key).",
            latency_seconds=0.0,
        )
    # OpenAI Responses API dengan tool web_search (via urllib, tanpa SDK).
    if openai_key:
        try:
            payload = json.dumps({
                "model": "gpt-5.2",
                "input": (
                    "Cari berita dan fakta terbaru yang relevan untuk pertanyaan "
                    f"forecasting berikut, dan ringkas dengan sumber:\n{question_text}"
                ),
                "tools": [{"type": "web_search"}],
            }).encode()
            req = urllib.request.Request(
                "https://api.openai.com/v1/responses",
                data=payload,
                headers={
                    "Authorization": f"Bearer {openai_key}",
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            texts = [
                c.get("text", "")
                for item in data.get("output", [])
                for c in item.get("content", [])
                if isinstance(c, dict) and c.get("type") == "output_text"
            ]
            joined = "\n".join(t for t in texts if t).strip()
            if joined:
                return ProviderResult(
                    name="native_search", status="ok", text=joined[:6000],
                    latency_seconds=round(time.monotonic() - start, 2),
                )
        except Exception as exc:  # noqa: BLE001
            return ProviderResult(
                name="native_search", status="error",
                text=f"Native search (OpenAI) gagal: {exc}",
                latency_seconds=round(time.monotonic() - start, 2),
            )
    return ProviderResult(
        name="native_search", status="empty",
        text="Native search tidak mengembalikan hasil.",
        latency_seconds=round(time.monotonic() - start, 2),
    )


# ---------------------------------------------------------------------------
# Financial — yfinance (opsional) / FRED (butuh FRED_API_KEY).
# ---------------------------------------------------------------------------

async def financial_provider(question_text: str) -> ProviderResult:
    """Data finansial: deteksi ticker/seri dari teks pertanyaan, lalu ambil
    harga/seri terbaru. Di-skip bila yfinance + FRED sama-sama tidak ada."""
    import time

    start = time.monotonic()
    tickers = re.findall(r"\b[A-Z]{2,5}\b", question_text)
    # Ticker kandidat: kata kapital yang umum (S&P, NASDAQ, BTC, ETH, ...).
    known = {"SPX", "SPY", "QQQ", "DJI", "NASDAQ", "BTC", "ETH", "SOL", "XRP",
             "GOLD", "OIL", "EURUSD", "GBPUSD", "DXY", "VIX", "AAPL", "MSFT",
             "NVDA", "GOOGL", "AMZN", "META", "TSLA"}
    symbols = [t for t in tickers if t in known][:3]
    fred_key = os.environ.get("FRED_API_KEY")
    if not symbols and not fred_key:
        return ProviderResult(
            name="financial", status="skipped",
            text="Tidak ada simbol finansial terdeteksi dan FRED tidak dikonfigurasi.",
            latency_seconds=0.0,
        )
    lines: list[str] = []
    try:
        import yfinance as yf  # type: ignore

        for sym in symbols:
            ticker = yf.Ticker(sym)
            hist = ticker.history(period="5d")
            if hist is not None and not hist.empty:
                last = hist["Close"].iloc[-1]
                lines.append(f"- {sym}: close terakhir {last:.2f} (5 hari terakhir)")
    except ImportError:
        lines.append("- yfinance tidak terpasang — lewati harga saham.")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"- yfinance gagal: {exc.__class__.__name__}")
    if fred_key:
        lines.append("- FRED: kunci ada, tapi seri FRED spesifik per pertanyaan belum dipetakan (TODO saat ada pertanyaan ekonomi).")
    text = "\n".join(lines)
    return ProviderResult(
        name="financial",
        status="ok" if lines else "empty",
        text=text,
        latency_seconds=round(time.monotonic() - start, 2),
    )


# Registry nama provider -> fungsi (dipakai orchestrator).
PROVIDER_FUNCS = {
    "exa": exa_provider,
    "tavily": tavily_provider,
    "market_snapshot": market_snapshot_provider,
    "resolution_source": resolution_source_provider,
    "asknews": asknews_provider,
    "native_search": native_search_provider,
    "financial": financial_provider,
}
