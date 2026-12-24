"""Throttle RPM + penghitung kuota harian per provider (tier gratis).

Free tier tidak dibatasi uang, tapi dibatasi KUOTA: request/menit (RPM),
request/hari (RPD), dan token/hari (TPD, membatasi Groq). Modul ini menjaga
bot berhenti SEBELUM kena limit provider — bukan sesudahnya:

- :class:`RateLimiter` — antre serial antar call per provider: jeda minimum
  antar call = 60/RPM (+ margin kecil). Burst 10 pertanyaan bersamaan
  diantre, bukan ditembak paralel tanpa jeda.
- :class:`QuotaTracker` — hitung jumlah call (dan estimasi token) per
  provider per hari, reset sesuai zona waktu provider (Gemini 00:00
  Pacific, OpenRouter/Groq/Z.ai 00:00 UTC). Berhenti memanggil provider
  yang sudah >=90% dari batas hariannya. State disimpan di file JSON lokal
  (default ``.quota_state.json`` di root repo — TIDAK di-commit, lihat
  .gitignore); bila file tidak bisa ditulis, tracker jalan in-memory +
  log peringatan, tidak pernah mematikan bot.

Batas angka dibaca dari config.yaml (field ``free_rpm``/``free_rpd``/
``free_tpd``/``quota_reset_tz`` tiap model) — TIDAK ada angka yang
di-hardcode di sini kecuali ambang berhenti 90% dan estimasi token/call.

Tidak ada network, tidak ada kunci: unit test jalan murni lokal.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Berhenti memanggil provider yang sudah mencapai 90% batas hariannya —
# sisa 10% adalah margin untuk call yang sedang berjalan / retry.
STOP_AT_FRACTION = 0.9

# Estimasi token per call forecast (prompt + output). Dipakai HANYA untuk
# melacak TPD Groq (200.000/hari); angka ~4.000/call dari free-tier-v2.md §1c.
ESTIMATED_TOKENS_PER_CALL = 4000

DEFAULT_STATE_FILENAME = ".quota_state.json"


def quota_key(provider: str, model_name: str) -> str:
    """Kunci penghitung kuota untuk satu model.

    OpenRouter membatasi SEMUA model ``:free`` bersama dalam satu akun
    (50 RPD dipakai bersama) — jadi semua model OpenRouter berbagi satu
    kunci. Google/Groq membatasi per model (per project / per organisasi).
    """
    if provider == "openrouter":
        return "openrouter:free-shared"
    return f"{provider}:{model_name}"


def min_interval_seconds(rpm: int) -> float:
    """Jeda minimum antar call agar di bawah RPM (dengan margin 0,2 dtk)."""
    if not rpm or rpm <= 0:
        return 0.0
    return 60.0 / rpm + 0.2


def default_state_path() -> Path:
    """Path file state kuota (bisa di-override env QUOTA_STATE_PATH)."""
    override = os.environ.get("QUOTA_STATE_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / DEFAULT_STATE_FILENAME


class QuotaTracker:
    """Penghitung call/hari per provider, persisten di file JSON lokal."""

    def __init__(
        self,
        state_path: Path | str | None = None,
        reset_tz_by_key: dict[str, str] | None = None,
    ):
        # state_path=None -> mode in-memory (dipakai unit test).
        self.state_path = Path(state_path) if state_path is not None else None
        self._reset_tz = dict(reset_tz_by_key or {})
        self._counts: dict[str, dict] = {}
        if self.state_path is not None:
            self._load()

    # -- tanggal ---------------------------------------------------------

    def _tz_for(self, key: str) -> ZoneInfo:
        try:
            return ZoneInfo(self._reset_tz.get(key, "UTC"))
        except Exception:  # noqa: BLE001 — tz tidak dikenal -> UTC
            return ZoneInfo("UTC")

    def _today(self, key: str) -> str:
        return datetime.now(self._tz_for(key)).date().isoformat()

    # -- state file ------------------------------------------------------

    def _load(self) -> None:
        assert self.state_path is not None
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._counts = data
        except Exception as exc:  # noqa: BLE001 — state rusak -> mulai baru
            logger.warning("Quota state tidak bisa dibaca (%s) — mulai dari 0.", exc)
            self._counts = {}

    def _save(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(self._counts, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001 — lanjut in-memory
            logger.warning("Quota state tidak bisa disimpan (%s) — lanjut in-memory.", exc)

    # -- pencatatan ------------------------------------------------------

    def _entry(self, key: str) -> dict:
        today = self._today(key)
        entry = self._counts.get(key)
        if not entry or entry.get("day") != today:
            entry = {"day": today, "requests": 0, "tokens": 0, "exhausted": False}
            self._counts[key] = entry
        return entry

    def record(self, key: str, tokens: int = 0) -> None:
        """Catat 1 call berhasil (atau yang dihitung provider) ke provider ini."""
        entry = self._entry(key)
        entry["requests"] += 1
        entry["tokens"] += max(0, tokens)
        self._save()

    def mark_exhausted(self, key: str) -> None:
        """Tandai provider ini habis untuk hari ini (mis. habis kena 429).

        Call berikutnya ke provider ini dilewati langsung tanpa mencoba —
        fallback pindah ke model berikut dalam rantai.
        """
        entry = self._entry(key)
        entry["exhausted"] = True
        logger.info("quota_exhausted: %s %s", key, entry["day"])
        self._save()

    # -- pembacaan -------------------------------------------------------

    def count_requests(self, key: str) -> int:
        return int(self._entry(key).get("requests", 0))

    def count_tokens(self, key: str) -> int:
        return int(self._entry(key).get("tokens", 0))

    def is_exhausted(
        self, key: str, rpd: int = 0, tpd: int = 0, stop_at: float = STOP_AT_FRACTION
    ) -> bool:
        """True bila provider ini sudah tidak boleh dipanggil hari ini."""
        entry = self._entry(key)
        if entry.get("exhausted"):
            return True
        if rpd and entry["requests"] >= rpd * stop_at:
            return True
        if tpd and entry["tokens"] >= tpd * stop_at:
            return True
        return False

    def summary(self) -> dict[str, dict]:
        """Ringkasan pemakaian hari ini per provider (untuk log akhir run)."""
        return {
            key: {
                "day": entry.get("day"),
                "requests": entry.get("requests", 0),
                "tokens": entry.get("tokens", 0),
                "exhausted": bool(entry.get("exhausted")),
            }
            for key, entry in sorted(self._counts.items())
        }


class RateLimiter:
    """Jeda minimum antar call per provider (RPM). Satu limiter dipakai
    bersama semua pertanyaan dalam satu run — burst diantre serial."""

    def __init__(self) -> None:
        self._last_call: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str, min_interval: float) -> None:
        """Tunggu sampai boleh call lagi ke provider `key`."""
        if min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            last = self._last_call.get(key)
            if last is not None:
                wait = min_interval - (now - last)
                if wait > 0:
                    await asyncio.sleep(wait)
                    now = time.monotonic()
            self._last_call[key] = now
