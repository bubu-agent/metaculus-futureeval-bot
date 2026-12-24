"""Guardrail biaya — integrasi gaya MonetaryCostManager forecasting-tools.

Prinsip:
- Estimasi biaya dihitung dari HARGA di config.yaml (bukan dari run berbayar).
- Langkah `plan` GRATIS: menghitung estimasi biaya sebelum jalan, tanpa
  satu pun API call (ala langkah `plan` backtest nostreambot).
- Hard stop: bila belanja musim (aktual + proyeksi) mendekati cap tier,
  bot berhenti forecast dan TIDAK mengeluarkan biaya lagi.
- Tier gratis: semua model berharga $0 -> estimasi selalu $0, tapi tetap
  dicek terhadap kuota request/hari (lihat FREE_TIER.md).

Modul ini tidak memanggil API apa pun dan tidak membaca kunci.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import BotConfig, ModelSpec, TierConfig


@dataclass(frozen=True)
class TokenProfile:
    """Profil token per pertanyaan (estimasi; dihitung ulang dari pemakaian
    nyata saat bot jalan — angka di sini hanya untuk `plan`).

    Default mengikuti derivasi ilustratif bot-prep §3 tier Kuat yang
    diskalakan ke tier: riset berat = banyak input, forecast = output.
    """

    research_input_tokens: int = 0
    research_output_tokens: int = 0
    forecast_input_tokens_per_model: int = 0
    forecast_output_tokens_per_model: int = 0
    parser_input_tokens: int = 0
    parser_output_tokens: int = 0
    summarizer_input_tokens: int = 0
    summarizer_output_tokens: int = 0


# Profil token default per tier (estimasi kasar untuk `plan`; BUKAN janji).
DEFAULT_TOKEN_PROFILES: dict[str, TokenProfile] = {
    "free": TokenProfile(
        research_input_tokens=8_000,
        research_output_tokens=1_000,
        forecast_input_tokens_per_model=12_000,
        forecast_output_tokens_per_model=1_500,
    ),
    "hemat": TokenProfile(
        research_input_tokens=20_000,
        research_output_tokens=2_000,
        forecast_input_tokens_per_model=25_000,
        forecast_output_tokens_per_model=2_000,
        parser_input_tokens=3_000,
        parser_output_tokens=500,
        summarizer_input_tokens=10_000,
        summarizer_output_tokens=1_000,
    ),
    "tengah": TokenProfile(
        research_input_tokens=60_000,
        research_output_tokens=5_000,
        forecast_input_tokens_per_model=75_000,
        forecast_output_tokens_per_model=4_000,
        parser_input_tokens=5_000,
        parser_output_tokens=800,
        summarizer_input_tokens=20_000,
        summarizer_output_tokens=2_000,
    ),
    "kuat": TokenProfile(
        research_input_tokens=150_000,
        research_output_tokens=10_000,
        forecast_input_tokens_per_model=150_000,
        forecast_output_tokens_per_model=6_000,
        parser_input_tokens=8_000,
        parser_output_tokens=1_000,
        summarizer_input_tokens=40_000,
        summarizer_output_tokens=3_000,
    ),
}


def _cost_for_tokens(model: ModelSpec, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * model.price_in_usd_per_1m_token / 1_000_000
        + output_tokens * model.price_out_usd_per_1m_token / 1_000_000
    )


def estimate_question_cost(
    cfg: BotConfig,
    tier: TierConfig,
    profile: TokenProfile | None = None,
) -> float:
    """Estimasi biaya USD untuk SATU pertanyaan di tier ini.

    Dihitung dari harga registry + profil token; tanpa API call.
    Model gratis (harga 0) -> $0.
    """
    profile = profile or DEFAULT_TOKEN_PROFILES.get(
        tier.name, TokenProfile()
    )
    total = 0.0
    researcher = cfg.model(tier.researcher_model) if tier.researcher_model else None
    if researcher is not None:
        total += _cost_for_tokens(
            researcher,
            profile.research_input_tokens,
            profile.research_output_tokens,
        )
    for forecaster in tier.forecasters:
        model = cfg.model(forecaster.model)
        total += _cost_for_tokens(
            model,
            profile.forecast_input_tokens_per_model,
            profile.forecast_output_tokens_per_model,
        )
    if tier.parser_model:
        total += _cost_for_tokens(
            cfg.model(tier.parser_model),
            profile.parser_input_tokens,
            profile.parser_output_tokens,
        )
    if tier.summarizer_model:
        total += _cost_for_tokens(
            cfg.model(tier.summarizer_model),
            profile.summarizer_input_tokens,
            profile.summarizer_output_tokens,
        )
    return round(total, 4)


def estimate_season_cost(
    cfg: BotConfig,
    tier: TierConfig,
    n_questions: int | None = None,
    profile: TokenProfile | None = None,
) -> float:
    """Estimasi biaya semusim: per-pertanyaan x jumlah pertanyaan."""
    n = n_questions or tier.cost.questions_per_season_estimate
    return round(estimate_question_cost(cfg, tier, profile) * n, 2)


@dataclass
class CostLedger:
    """Pelacak belanja musim. Hard stop bila cap tercapai.

    `spent_usd` diisi dari pemakaian nyata (MonetaryCostManager saat run);
    di mode plan/dry-run nilainya 0 dan ledger hanya memproyeksikan.
    """

    season_cap_usd: float
    spent_usd: float = 0.0
    questions_forecasted: int = 0
    history: list[float] = field(default_factory=list)

    def record(self, cost_usd: float) -> None:
        if cost_usd < 0:
            raise ValueError("Biaya negatif tidak masuk akal.")
        self.spent_usd = round(self.spent_usd + cost_usd, 4)
        self.questions_forecasted += 1
        self.history.append(cost_usd)

    @property
    def remaining_usd(self) -> float:
        return round(self.season_cap_usd - self.spent_usd, 4)

    @property
    def hard_stop_reached(self) -> bool:
        """Cap tercapai: berhenti, JANGAN keluar biaya lagi.

        Cap $0 (tier gratis) artinya 'tidak boleh ada belanja uang sama
        sekali' — bukan 'sudah habis'. Karena model gratis berharga $0,
        spent tetap $0 dan hard stop TIDAK boleh menyala; yang dijaga di
        tier gratis adalah kuota request/hari, bukan uang.
        """
        return self.season_cap_usd > 0 and self.spent_usd >= self.season_cap_usd

    def projected_total(self, estimated_per_question: float, remaining_questions: int) -> float:
        return round(
            self.spent_usd + estimated_per_question * remaining_questions, 2
        )

    def would_exceed_cap(
        self, estimated_per_question: float, remaining_questions: int
    ) -> bool:
        return (
            self.projected_total(estimated_per_question, remaining_questions)
            > self.season_cap_usd
        )

    def can_afford_one_more(self, estimated_per_question: float) -> bool:
        return (self.spent_usd + estimated_per_question) <= self.season_cap_usd


def plan_report(cfg: BotConfig, tier_name: str | None = None) -> str:
    """Laporan `plan` GRATIS — hitung estimasi biaya sebelum jalan.

    Tidak memanggil API, tidak membaca kunci, tidak mengeluarkan uang.
    """
    # Sengaja memakai cfg.tiers[...] langsung, bukan cfg.tier() — plan harus
    # bisa menghitung tier yang sedang NONAKTIF (mis. Kuat yang dibatalkan)
    # untuk perbandingan, sementara cfg.tier() tetap menolak MENJALANKANNYA.
    if tier_name is None:
        tier_name = cfg.default_tier
    if tier_name not in cfg.tiers:
        raise ValueError(
            f"Tier tidak dikenal: {tier_name!r}. "
            f"Tier yang ada: {sorted(cfg.tiers)}"
        )
    tier = cfg.tiers[tier_name]
    per_q = estimate_question_cost(cfg, tier)
    season = estimate_season_cost(cfg, tier)
    n = tier.cost.questions_per_season_estimate
    cap = tier.cost.season_cap_usd
    ledger = CostLedger(season_cap_usd=cap)
    within_cap = season <= cap if cap > 0 else True

    lines = [
        f"PLAN — tier: {tier.name} ({tier.description})",
        f"  Model forecaster: {', '.join(f.model for f in tier.forecasters)}",
        f"  Riset: {tier.research.depth} "
        f"(provider: {', '.join(tier.research.providers) or 'tidak ada'})",
        f"  Estimasi biaya: ${per_q:.4f}/pertanyaan",
        f"  Estimasi semusim ({n} pertanyaan): ${season:.2f}",
        f"  Cap musim tier: ${cap:.2f}",
        f"  Dalam cap: {'YA' if within_cap else 'TIDAK — TURUNKAN TIER / KURANGI PERTANYAAN'}",
        f"  Hard stop: berhenti bila belanja mencapai ${cap:.2f}",
    ]
    if tier.fallback_models:
        lines.append(
            "  Rantai fallback: "
            + " -> ".join([f.model for f in tier.forecasters] + list(tier.fallback_models))
        )
    if tier.name == "free":
        lines.append(
            "  Catatan: $0 uang, tapi dibatasi KUOTA request/hari model gratis "
            "(lihat FREE_TIER.md) — bukan biaya. Throttle RPM + penghitung "
            "kuota harian aktif; bila semua fallback habis, pertanyaan "
            "dilewati hari itu (tidak naik ke model berbayar)."
        )
    if not within_cap and cap > 0:
        lines.append(
            f"  Proyeksi melebihi cap ${cap - season:.2f} — "
            "jalankan `plan` lagi setelah mengubah config."
        )
    _ = ledger  # ledger dipakai saat run nyata, bukan di plan.
    return "\n".join(lines)
