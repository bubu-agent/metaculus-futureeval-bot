"""Rantai fallback model gratis — coba model berikut untuk pertanyaan yang
SAMA bila model utama gagal.

Pemicu fallback (hanya ini yang dianggap "coba model lain"):
- HTTP 429 / rate limit / kuota habis / resource exhausted
- Model 404 / tidak ditemukan (ID katalog berputar, mis. OpenRouter :free)
- Error server 5xx (sementara)

Error LAIN (mis. prompt tidak valid, parse gagal, auth salah) BUKAN
pemicu fallback — langsung dilempar, karena ganti model tidak membantu.

Aturan keras:
- Rantai TIDAK PERNAH berisi model berbayar bila tier-nya gratis
  (ditegakkan saat load config — ensemble/config.py).
- Bila SEMUA model dalam rantai habis/gagal di hari itu, pertanyaan
  DILEWATI hari itu (log ``quota_exhausted``), lanjut besok setelah reset.
  JANGAN auto-upgrade ke model berbayar.
- Tiap kandidat yang kena 429 dicoba ulang SEKALI dengan backoff
  eksponensial, baru pindah ke kandidat berikut.
- Sebelum memanggil, cek :class:`QuotaTracker` (lewati provider yang sudah
  >=90% kuota harian) dan :class:`RateLimiter` (jeda antar call per RPM).

Tidak ada network di modul ini selain lewat callable LLM yang disuntikkan
pemanggil — unit test memakai LLM palsu.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from ensemble import quota as quota_mod
from ensemble.config import ModelSpec

logger = logging.getLogger(__name__)

# Retry 429 pada model yang sama: 1x, lalu fallback. Backoff dasar 5 dtk
# (5 -> 15 -> 45 bila max_retries dinaikkan). Di unit test pakai 0.
DEFAULT_MAX_RETRIES_PER_MODEL = 1
DEFAULT_BASE_BACKOFF_SECONDS = 5.0


class AllFallbacksFailed(RuntimeError):
    """Semua model dalam rantai gagal untuk pertanyaan ini."""

    def __init__(self, tried: list[str], last_error: BaseException):
        super().__init__(
            f"Semua fallback gagal ({' -> '.join(tried)}): {last_error}"
        )
        self.tried = tried
        self.last_error = last_error


def is_retryable_error(exc: BaseException) -> bool:
    """Apakah error ini layak dicoba ke model lain (kuota / model / 5xx)?"""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if isinstance(status, int):
        if status == 429 or status == 404 or 500 <= status < 600:
            return True
        return False
    text = f"{type(exc).__name__}: {exc}".lower()
    markers = (
        "429",
        "rate limit",
        "rate_limit",
        "too many requests",
        "quota",
        "resource exhausted",
        "insufficient_quota",
        "model not found",
        "not found",
        "404",
        "overloaded",
        "service unavailable",
        "internal error",
        "500",
        "502",
        "503",
    )
    return any(m in text for m in markers)


def is_quota_error(exc: BaseException) -> bool:
    """Apakah error ini menandakan kuota provider habis (bukan sekadar 404)?"""
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status == 429:
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(
        m in text
        for m in ("429", "rate limit", "quota", "resource exhausted", "insufficient_quota")
    )


async def invoke_with_fallback(
    candidates: list[tuple[ModelSpec, object]],
    arg,
    *,
    quota: quota_mod.QuotaTracker | None = None,
    throttle: quota_mod.RateLimiter | None = None,
    max_retries_per_model: int = DEFAULT_MAX_RETRIES_PER_MODEL,
    base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
    invoke_fn: Callable[[object, object], Awaitable[str]] | None = None,
) -> tuple[str, ModelSpec]:
    """Coba kandidat BERURUTAN sampai satu berhasil.

    ``candidates``: [(ModelSpec, llm), ...] — llm cukup punya ``invoke``.
    ``arg``: argumen untuk ``llm.invoke`` (prompt str, atau list messages
    untuk agen riset). ``invoke_fn`` boleh meng-override cara memanggil.

    Return (hasil, spec model yang berhasil). Raise AllFallbacksFailed bila
    semua gagal, atau error aslinya bila tidak retryable.
    """
    if invoke_fn is None:
        async def invoke_fn(llm, a):  # noqa: F811
            return await llm.invoke(a)

    tried: list[str] = []
    last_error: BaseException | None = None

    for spec, llm in candidates:
        key = quota_mod.quota_key(spec.provider, spec.name)
        if quota is not None and quota.is_exhausted(key, spec.free_rpd, spec.free_tpd):
            logger.info(
                "Fallback: lewati %s (kuota harian >=90%% atau habis).",
                spec.name,
            )
            tried.append(f"{spec.name} (kuota habis)")
            continue
        tried.append(spec.name)

        for attempt in range(max_retries_per_model + 1):
            if throttle is not None:
                await throttle.acquire(key, quota_mod.min_interval_seconds(spec.free_rpm))
            try:
                result = await invoke_fn(llm, arg)
            except Exception as exc:  # noqa: BLE001 — klasifikasi di bawah
                last_error = exc
                if not is_retryable_error(exc):
                    raise
                if is_quota_error(exc) and quota is not None:
                    quota.mark_exhausted(key)
                if attempt < max_retries_per_model:
                    backoff = base_backoff_seconds * (2 ** attempt)
                    logger.warning(
                        "Fallback: %s gagal (%s) — retry %.0f dtk (percobaan %d).",
                        spec.name, exc, backoff, attempt + 1,
                    )
                    await asyncio.sleep(backoff)
                    continue
                logger.warning(
                    "Fallback: %s gagal (%s) — pindah ke model berikut.",
                    spec.name, exc,
                )
                break
            else:
                if quota is not None:
                    quota.record(key, tokens=quota_mod.ESTIMATED_TOKENS_PER_CALL)
                if spec.name != candidates[0][0].name:
                    logger.info("Fallback: berhasil memakai %s.", spec.name)
                return result, spec

    assert last_error is not None  # kandidat kosong sudah dicek pemanggil
    raise AllFallbacksFailed(tried, last_error)
