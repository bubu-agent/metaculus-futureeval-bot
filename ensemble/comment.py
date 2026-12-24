"""Komentar penalaran tertulis — WAJIB di tiap forecast (private).

Aturan turnamen: bot harus menulis komentar berisi forecast di tiap pertanyaan
yang di-forecast, dan komentar itu WAJIB private (is_private=true).
Tanpa komentar = tidak berhak hadiah.

Komentar dibangun dari blok forecast terstruktur tiap model (bukan teks bebas
tanpa isi): ringkasan forecast, penalaran per model, sumber riset, dan
diagnostik. Modul ini hanya memformat + memvalidasi; pengiriman dilakukan
oleh ensemble_bot (dengan is_private=true).

KEPATUHAN — Community Prediction (CP):
CP BOLEH dipakai sebagai SATU input riset, BUKAN salinan. Fungsi di sini
menolak teks komentar yang secara harfiah hanya menyalin CP tanpa penalaran
(`contains_only_community_prediction`): komentar harus memuat penalaran
independen tiap model. Lihat config.yaml `compliance`.
"""

from __future__ import annotations

import re


class CommentError(ValueError):
    """Komentar tidak memenuhi syarat wajib turnamen."""


def _clean(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", (text or "").strip())


def build_private_comment(
    *,
    question_text: str,
    question_url: str,
    forecast_summary: str,
    per_model_reasoning: list[tuple[str, str]],
    research_sources: list[str] | None = None,
    diagnostics: str = "",
    max_chars: int = 8000,
) -> str:
    """Susun komentar penalaran dari blok forecast terstruktur.

    - `per_model_reasoning`: [(nama_model, penalaran), ...] — WAJIB minimal 1
      entri non-kosong, kalau tidak CommentError (tanpa penalaran = tidak
      boleh publish).
    - `research_sources`: daftar sumber (URL/judul) yang dipakai riset.
    - Hasil dipotong ke `max_chars` dengan penanda bila terpotong.
    """
    reasoning = [(m, _clean(r)) for m, r in per_model_reasoning if _clean(r)]
    if not reasoning:
        raise CommentError(
            "Komentar wajib memuat penalaran minimal satu model. "
            "Tanpa penalaran = tidak berhak hadiah, forecast tidak boleh publish."
        )
    forecast_summary = _clean(forecast_summary)
    if not forecast_summary:
        raise CommentError("Komentar wajib memuat ringkasan forecast.")

    lines: list[str] = [
        "## Forecast",
        "",
        forecast_summary,
        "",
        "## Reasoning",
        "",
    ]
    for model_name, text in reasoning:
        lines.append(f"### {model_name}")
        lines.append("")
        lines.append(text)
        lines.append("")

    sources = [s.strip() for s in (research_sources or []) if s and s.strip()]
    if sources:
        lines.append("## Research sources")
        lines.append("")
        for source in sources:
            lines.append(f"- {source}")
        lines.append("")

    diagnostics = _clean(diagnostics)
    if diagnostics:
        lines.append("## Diagnostics")
        lines.append("")
        lines.append(diagnostics)
        lines.append("")

    lines.append(
        "_Bot hobbyist solo — forecast dibuat otomatis oleh ensemble model, "
        "bukan salinan Community Prediction. Penalaran di atas adalah "
        "penalaran independen tiap model._"
    )
    comment = "\n".join(lines).strip()
    if len(comment) > max_chars:
        comment = comment[: max_chars - 20].rstrip() + "\n…[dipotong]"
    return comment


def contains_only_community_prediction(
    comment: str, community_prediction_text: str
) -> bool:
    """Deteksi kasar: komentar yang isinya hanya CP tanpa penalaran sendiri.

    Yang diperiksa adalah bagian Reasoning (bukan seluruh komentar — bagian
    Forecast memang wajar menyebut angka yang mirip CP). Flag bila isi
    Reasoning praktis identik dengan teks CP, terkandung di dalamnya, atau
    hanya CP ditambah sedikit kata.
    """
    if not community_prediction_text or not community_prediction_text.strip():
        return False
    body = _clean(comment)
    if not body:
        return True
    # Ambil bagian Reasoning saja; bila tidak ada, pakai seluruh komentar.
    reasoning = body
    if "## Reasoning" in body:
        reasoning = body.split("## Reasoning", 1)[1]
    # Buang seksi setelah Reasoning (sources/diagnostics bukan penalaran).
    reasoning = re.split(r"\n## ", reasoning, maxsplit=1)[0]
    norm = lambda s: re.sub(r"\s+", " ", re.sub(r"#+\s*", "", s)).strip().lower()
    reason_n, cp_n = norm(reasoning), norm(_clean(community_prediction_text))
    if not reason_n:
        return True
    if reason_n == cp_n:
        return True
    if reason_n in cp_n:
        return True
    if cp_n in reason_n and len(reason_n) < 1.5 * len(cp_n):
        return True
    return False


def validate_comment_for_publish(
    comment: str, community_prediction_text: str = ""
) -> None:
    """Gate terakhir sebelum publish: komentar harus ada, berisi penalaran,
    dan bukan salinan mentah Community Prediction."""
    if not _clean(comment):
        raise CommentError("Komentar kosong — forecast tidak boleh publish.")
    if "## Reasoning" not in comment:
        raise CommentError(
            "Komentar tidak memuat bagian Reasoning — forecast tidak boleh publish."
        )
    if contains_only_community_prediction(comment, community_prediction_text):
        raise CommentError(
            "Komentar terdeteksi hanya menyalin Community Prediction tanpa "
            "penalaran independen — dilarang aturan turnamen."
        )
