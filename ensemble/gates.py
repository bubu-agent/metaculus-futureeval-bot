"""Gate + anggaran waktu per pertanyaan (aturan turnamen: buka hanya 3 jam).

Aturan yang ditegakkan modul ini:
1. Gate "pertanyaan masih buka" dicek SEBELUM kirim forecast + komentar,
   dengan margin keamanan sebelum jam tutup.
2. Anggaran waktu dihitung dari jam tutup pertanyaan:
   - waktu cukup  -> jalur penuh (riset + agentic loop bila tier mengizinkan)
   - waktu mepet  -> jalur cepat (riset ringan, tanpa agentic loop)
   - waktu habis  -> lewati pertanyaan, jangan publish setengah jalan.
3. Guard jumlah forecaster minimum: bila forecaster valid kurang dari
   minimum tier, lewati pertanyaan (jangan publish hasil satu model yang
   gagal sebagian di tier ensemble).

Semua fungsi murni (menerima waktu sebagai argumen) supaya bisa diuji
tanpa jam nyata / tanpa API.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class TimeBudget:
    """Anggaran waktu satu pertanyaan, dihitung dari jam tutupnya."""

    close_time: datetime
    now: datetime
    fast_path_below_minutes: float = 45.0
    skip_below_minutes: float = 10.0
    publish_safety_margin_minutes: float = 5.0

    @property
    def remaining(self) -> timedelta:
        return self.close_time - self.now

    @property
    def remaining_minutes(self) -> float:
        return self.remaining.total_seconds() / 60.0

    @property
    def is_open(self) -> bool:
        """Masih buka dengan margin keamanan untuk publish?"""
        return self.remaining_minutes > self.publish_safety_margin_minutes

    @property
    def should_skip(self) -> bool:
        """Tidak sempat publish dengan aman — lewati pertanyaan."""
        return self.remaining_minutes <= self.skip_below_minutes

    @property
    def use_fast_path(self) -> bool:
        """Waktu mepet: jalur cepat (riset ringan, tanpa agentic loop)."""
        return (
            not self.should_skip
            and self.remaining_minutes <= self.fast_path_below_minutes
        )

    @property
    def mode(self) -> str:
        if self.should_skip:
            return "skip"
        if self.use_fast_path:
            return "fast"
        return "full"


def build_time_budget(
    close_time: datetime,
    now: datetime | None = None,
    *,
    fast_path_below_minutes: float = 45.0,
    skip_below_minutes: float = 10.0,
    publish_safety_margin_minutes: float = 5.0,
) -> TimeBudget:
    """Bangun TimeBudget; `now` default = waktu UTC sekarang."""
    now = now or datetime.now(timezone.utc)
    if close_time.tzinfo is None:
        close_time = close_time.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return TimeBudget(
        close_time=close_time,
        now=now,
        fast_path_below_minutes=fast_path_below_minutes,
        skip_below_minutes=skip_below_minutes,
        publish_safety_margin_minutes=publish_safety_margin_minutes,
    )


def check_still_open(
    close_time: datetime,
    now: datetime | None = None,
    safety_margin_minutes: float = 5.0,
) -> bool:
    """Gate terakhir sebelum kirim forecast + komentar.

    Mengembalikan False bila pertanyaan sudah tutup atau terlalu dekat
    dengan jam tutup untuk publish dengan aman. Pemanggil WAJIB memanggil
    ini sesaat sebelum publish, bukan hanya di awal pipeline.
    """
    budget = build_time_budget(
        close_time, now, publish_safety_margin_minutes=safety_margin_minutes
    )
    return budget.is_open


def check_min_forecasters(n_valid: int, minimum: int) -> bool:
    """Guard jumlah forecaster: True bila cukup forecaster valid untuk publish."""
    if minimum < 1:
        raise ValueError("minimum forecaster harus >= 1.")
    return n_valid >= minimum


def sort_by_closing_time(
    questions: list,
    close_time_attr: str = "close_time",
) -> list:
    """Urutkan pertanyaan dari yang paling cepat tutup (deadline paling ketat
    dikerjakan dulu — penting saat 5-10 pertanyaan terbuka bersamaan)."""
    return sorted(
        questions,
        key=lambda q: getattr(q, close_time_attr),
    )
