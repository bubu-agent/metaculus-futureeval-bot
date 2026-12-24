"""Agregasi ensemble — matematika murni, stdlib saja, tanpa API key.

Publish = RATA-RATA ensemble (bukan voting, bukan satu model terbaik):
- Binary: rata-rata probabilitas.
- Multiple choice: rata-rata per opsi, lalu dinormalisasi supaya jumlah = 1.
- Numeric / date: rata-rata pointwise CDF dari persentil tiap forecaster
  (ala nostreambot), lalu dibalik lagi menjadi persentil 10..90.

Semua fungsi di sini deterministik dan diuji tanpa kunci/API apa pun.
"""

from __future__ import annotations

import bisect
import logging
import math

logger = logging.getLogger(__name__)

# Persentil yang dipakai forecast numerik (template resmi memakai 10..90).
PERCENTILES = (10, 20, 40, 60, 80, 90)

BINARY_MIN = 0.01
BINARY_MAX = 0.99


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def average_binary(probabilities: list[float]) -> float:
    """Rata-rata probabilitas binary, di-clamp ke [0.01, 0.99]."""
    if not probabilities:
        raise ValueError("average_binary: daftar probabilitas kosong.")
    mean = sum(probabilities) / len(probabilities)
    return _clamp(mean, BINARY_MIN, BINARY_MAX)


def average_multiple_choice(
    predictions: list[dict[str, float]],
) -> dict[str, float]:
    """Rata-rata per opsi, lalu dinormalisasi supaya total = 1.

    Semua prediksi harus punya set opsi yang sama. Opsi dengan rata-rata
    negatif di-clamp ke 0 sebelum normalisasi.
    """
    if not predictions:
        raise ValueError("average_multiple_choice: daftar prediksi kosong.")
    options = list(predictions[0].keys())
    for pred in predictions:
        if set(pred.keys()) != set(options):
            raise ValueError(
                "average_multiple_choice: semua prediksi harus punya opsi yang sama."
            )
    n = len(predictions)
    averaged = {
        opt: _clamp(sum(p[opt] for p in predictions) / n, 0.0, 1.0)
        for opt in options
    }
    total = sum(averaged.values())
    if total <= 0:
        # Semua nol: bagi rata (tidak boleh ada distribusi kosong).
        return {opt: 1.0 / len(options) for opt in options}
    return {opt: value / total for opt, value in averaged.items()}


def _percentiles_to_cdf(
    percentiles: dict[int, float], grid: list[float]
) -> list[float]:
    """Ubah satu distribusi persentil menjadi CDF di atas grid nilai bersama.

    Interpolasi linear antar titik persentil; di luar rentang, CDF = 0
    (di bawah persentil terkecil) atau 1 (di atas persentil terbesar).
    """
    points = sorted(percentiles.items())  # [(pct, value), ...] terurut nilai
    values = [v for _, v in points]
    probs = [p / 100.0 for p, _ in points]
    cdf: list[float] = []
    for x in grid:
        if x < values[0]:
            cdf.append(0.0)
        elif x == values[0]:
            cdf.append(probs[0])
        elif x > values[-1]:
            cdf.append(1.0)
        elif x == values[-1]:
            # Tepat di titik persentil terakhir: CDF = persentil itu (0.9),
            # bukan 1.0 — kalau tidak, distribusi identik tidak dipertahankan
            # saat dibalik lagi menjadi persentil.
            cdf.append(probs[-1])
        else:
            i = bisect.bisect_right(values, x) - 1
            x0, x1 = values[i], values[i + 1]
            p0, p1 = probs[i], probs[i + 1]
            if x1 == x0:
                cdf.append(p1)
            else:
                cdf.append(p0 + (p1 - p0) * (x - x0) / (x1 - x0))
    return cdf


def _cdf_to_percentiles(cdf: list[float], grid: list[float]) -> dict[int, float]:
    """Balikkan CDF rata-rata menjadi persentil 10..90 (interpolasi linear)."""
    out: dict[int, float] = {}
    for pct in PERCENTILES:
        target = pct / 100.0
        if target <= cdf[0]:
            out[pct] = grid[0]
            continue
        if target >= cdf[-1]:
            out[pct] = grid[-1]
            continue
        i = bisect.bisect_left(cdf, target)
        if cdf[i] == target:
            out[pct] = grid[i]
            continue
        p0, p1 = cdf[i - 1], cdf[i]
        x0, x1 = grid[i - 1], grid[i]
        if p1 == p0:
            out[pct] = x1
        else:
            out[pct] = x0 + (x1 - x0) * (target - p0) / (p1 - p0)
    # Jaga monoton naik (pembulatan/interpolasi tidak boleh membalik urutan).
    ordered = [out[p] for p in PERCENTILES]
    for i in range(1, len(ordered)):
        if ordered[i] < ordered[i - 1]:
            ordered[i] = ordered[i - 1]
    return {p: v for p, v in zip(PERCENTILES, ordered)}


def _normalize_percentile_key(p) -> int:
    """Normalisasi kunci persentil ke skala 0-100.

    Parser forecasting_tools mengembalikan Percentile dengan skala 0-1
    (0.1, 0.2, ...), sementara ensemble memakai 0-100 (10, 20, ...).
    Kunci 0 < p <= 1 dikali 100; kunci lain dibulatkan apa adanya.
    """
    f = float(p)
    return int(round(f * 100)) if 0 < f <= 1 else int(round(f))


def complete_percentiles(dist: dict[int, float]) -> dict[int, float] | None:
    """Lengkapi persentil yang hilang ke set PERCENTILES.

    LLM kadang mengembalikan set persentil lain (mis. 25/50/75) atau hanya
    sebagian — bukan set yang diminta (10/20/40/60/80/90). Persentil yang
    hilang diisi dengan interpolasi linear dari titik-titik yang ada, dan
    ekstrapolasi datar di luar rentang titik yang ada. Return None bila
    distribusi punya kurang dari 2 titik (tidak ada yang bisa
    diinterpolasi) — pemanggil membuang distribusi itu.
    """
    norm = {_normalize_percentile_key(p): float(v) for p, v in dist.items()}
    present = sorted(norm.items())
    if len(present) < 2:
        return None
    filled: dict[int, float] = {}
    for p in PERCENTILES:
        if p in norm:
            filled[p] = norm[p]
            continue
        below = [(pp, vv) for pp, vv in present if pp < p]
        above = [(pp, vv) for pp, vv in present if pp > p]
        if below and above:
            (p0, v0), (p1, v1) = below[-1], above[0]
            filled[p] = v0 + (v1 - v0) * (p - p0) / (p1 - p0)
        elif below:
            filled[p] = below[-1][1]
        else:
            filled[p] = above[0][1]
    return filled


def average_numeric_cdf(
    distributions: list[dict[int, float]],
) -> dict[int, float]:
    """Rata-rata pointwise CDF dari beberapa distribusi persentil.

    Setiap distribusi adalah {persentil: nilai}; idealnya dengan persentil
    yang sama (10, 20, 40, 60, 80, 90). Distribusi yang persentilnya tidak
    lengkap dilengkapi dulu dengan interpolasi (lihat
    complete_percentiles); yang tidak bisa dilengkapi (<2 titik) dibuang
    dengan warning. Grid bersama = gabungan semua titik nilai; tiap CDF
    dievaluasi di grid itu, dirata-rata pointwise, lalu dibalik menjadi
    persentil lagi.
    """
    if not distributions:
        raise ValueError("average_numeric_cdf: daftar distribusi kosong.")
    completed: list[dict[int, float]] = []
    for dist in distributions:
        filled = complete_percentiles(dist)
        if filled is None:
            logger.warning(
                "average_numeric_cdf: distribusi dibuang "
                "(kurang dari 2 titik persentil)."
            )
            continue
        completed.append(filled)
    if not completed:
        raise ValueError(
            "average_numeric_cdf: tidak ada distribusi yang bisa dipakai."
        )
    distributions = completed
    for dist in distributions:
        values = [dist[p] for p in PERCENTILES]
        # Boleh datar (persentil sama — mis. ekstrapolasi datar atau
        # forecaster yakin di satu titik), tapi tidak boleh turun.
        if any(values[i] > values[i + 1] for i in range(len(values) - 1)):
            raise ValueError(
                "average_numeric_cdf: persentil harus naik seiring nilai."
            )
        if any(not math.isfinite(v) for v in values):
            raise ValueError("average_numeric_cdf: nilai tidak hingga.")

    grid = sorted({v for dist in distributions for v in dist.values()})
    if len(grid) < 2:
        # Semua forecaster sepakat di satu titik: kembalikan titik itu.
        value = grid[0] if grid else 0.0
        return {p: value for p in PERCENTILES}

    cdfs = [_percentiles_to_cdf(dist, grid) for dist in distributions]
    mean_cdf = [
        sum(cdf[i] for cdf in cdfs) / len(cdfs) for i in range(len(grid))
    ]
    return _cdf_to_percentiles(mean_cdf, grid)


def average_date_cdf(
    distributions: list[dict[int, float]],
) -> dict[int, float]:
    """Rata-rata CDF untuk pertanyaan tanggal.

    Sama seperti numerik, tapi nilai adalah epoch-seconds. Pemanggil yang
    mengubah tanggal <-> epoch; fungsi ini hanya merata-rata angkanya.
    """
    return average_numeric_cdf(distributions)
