"""ensemble_bot.py — Bot ensemble FutureEval dengan tier SWAPPABLE.

Cara pakai (TANPA keluar uang):
  # Langkah `plan` GRATIS — hitung estimasi biaya, tanpa API call:
  python ensemble_bot.py --plan [--tier free|hemat|tengah|kuat]
  # Dry-run (default): jalan penuh TANPA publish ke Metaculus:
  python ensemble_bot.py --mode test_questions [--tier free]
  # Publish nyata (HANYA bila sudah ada keputusan + kunci sebagai secret):
  python ensemble_bot.py --mode tournament --publish

ATURAN KERAS yang ditegakkan file ini:
- Default = dry-run (publish_reports_to_metaculus=False). Publish hanya
  dengan flag --publish + METACULUS_TOKEN di environment.
- Dry-run pun butuh METACULUS_TOKEN: API Metaculus mewajibkan autentikasi
  untuk mengambil pertanyaan. Tanpa token, CLI berhenti dengan pesan jelas
  (exit 2) sebelum memanggil framework.
- Tier & model TIDAK di-hardcode: semua dibaca dari config.yaml.
  Ganti tier = edit config / flag --tier, tanpa ubah kode.
- Komentar penalaran WAJIB (private) di tiap forecast; tanpa komentar yang
  valid, forecast TIDAK dipublish (CommentError -> pertanyaan dilewati).
- TIDAK ADA override manual forecast, re-run karena tidak suka hasil,
  atau penyalinan Community Prediction (CP hanya satu input riset).
- Gate "pertanyaan masih buka" dicek sebelum publish; hard stop biaya
  menghentikan belanja begitu cap musim tercapai.
- Mode live TIDAK PERNAH jalan tanpa kunci; semua test di repo ini
  dry-run / tanpa kunci.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ensemble import comment as comment_mod
from ensemble import config as config_mod
from ensemble import cost as cost_mod
from ensemble import gates as gates_mod
from ensemble import math as ensemble_math
from research.agent import BoundedResearchAgent
from research.orchestrator import ResearchOrchestrator, build_research_prompt

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CLI — `plan` jalan TANPA forecasting-tools (tanpa import berat).
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bot ensemble Metaculus FutureEval (tier swappable)."
    )
    parser.add_argument(
        "--tier",
        choices=["free", "hemat", "tengah", "kuat"],
        default=None,
        help="Tier config (default: dari config.yaml, yaitu tier termurah).",
    )
    parser.add_argument(
        "--mode",
        choices=["tournament", "test_questions"],
        default="test_questions",
        help="Target forecast (default: test_questions / bot-testing-area).",
    )
    parser.add_argument(
        "--plan",
        action="store_true",
        help="GRATIS: hitung estimasi biaya tier lalu keluar (tanpa API call).",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Publish forecast ke Metaculus (butuh METACULUS_TOKEN). "
        "Tanpa flag ini, bot jalan dry-run.",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path config.yaml (default: ./config.yaml).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    cfg = config_mod.load_config(args.config)

    if args.plan:
        # Langkah plan GRATIS — tanpa import forecasting-tools, tanpa API.
        # Plan BOLEH menghitung tier nonaktif (mis. Kuat) untuk perbandingan;
        # yang dilarang adalah MENJALANKAN tier nonaktif (cfg.tier() di bawah).
        print(cost_mod.plan_report(cfg, args.tier))
        return 0

    tier = cfg.tier(args.tier)

    if not os.environ.get("METACULUS_TOKEN"):
        # API Metaculus mewajibkan autentikasi bahkan untuk mengambil daftar
        # pertanyaan — dry-run tanpa token tidak bisa jalan, jadi berhenti
        # di sini dengan pesan jelas (exit 2), bukan traceback dari dalam
        # framework setelah ~25 detik. Berlaku juga untuk --publish.
        print(
            "ERROR: METACULUS_TOKEN tidak ada di environment. Bot butuh token "
            "Metaculus untuk mengambil pertanyaan — API Metaculus mewajibkan "
            "autentikasi bahkan untuk dry-run (tanpa --publish).\n"
            "Isi METACULUS_TOKEN sebagai GitHub secret (atau .env lokal), "
            "lalu ulangi. Langkah --plan tetap jalan tanpa token.",
            file=sys.stderr,
        )
        return 2

    # Import berat hanya di sini, setelah `plan` selesai.
    from ensemble_bot_impl import run_bot

    try:
        return asyncio.run(
            run_bot(cfg=cfg, tier_name=tier.name, mode=args.mode, publish=args.publish)
        )
    except ModuleNotFoundError as exc:
        print(
            "ERROR: paket forecasting-tools belum terpasang di environment ini "
            f"({exc}). Pasang dependensi open-source repo dulu:\n"
            "  uv sync\n"
            "lalu ulangi. Langkah --plan di atas tetap jalan tanpa paket itu.",
            file=sys.stderr,
        )
        return 3


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    raise SystemExit(main())
