"""Paket ensemble bot Metaculus FutureEval (swappable tier).

Submodul (semuanya bisa diuji tanpa API key / tanpa paid LLM call):
- config : loader config.yaml (satu-satunya sumber kebenaran tier/model/biaya)
- math   : agregasi ensemble (rata-rata binary / MC / CDF numerik)
- comment: komentar penalaran WAJIB (private) + deteksi salinan CP
- gates  : gate "masih buka" + anggaran waktu + guard forecaster minimum
- cost   : estimasi biaya, langkah `plan` gratis, hard stop cap musim
"""

from . import comment, config, cost, gates, math  # noqa: F401
