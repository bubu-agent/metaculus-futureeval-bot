"""Loader untuk config.yaml — satu-satunya sumber kebenaran tier/model/biaya.

Tidak ada daftar model yang di-hardcode di kode: semua pilihan model, peran,
kedalaman riset, dan cap biaya dibaca dari config.yaml. Ganti tier = edit
config (atau flag --tier), tanpa mengubah kode.

Bergantung hanya pada PyYAML (dependensi open-source) dan stdlib.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"

KNOWN_TIERS = ("free", "hemat", "tengah", "kuat")


@dataclass(frozen=True)
class ModelSpec:
    name: str
    provider: str
    litellm_id: str
    price_in_usd_per_1m_token: float
    price_out_usd_per_1m_token: float
    free_tier: bool = False
    free_limits: str = ""
    notes: str = ""
    # Limit free tier terstruktur (dibaca ensemble/quota.py untuk throttle
    # + penghitung kuota harian). 0 = tidak ada batas yang diketahui.
    free_rpm: int = 0
    free_rpd: int = 0
    free_tpd: int = 0
    # Zona waktu reset kuota harian ("America/Los_Angeles" untuk Gemini
    # = 00:00 Pacific; "UTC" untuk OpenRouter/Groq/Z.ai).
    quota_reset_tz: str = "UTC"
    # Endpoint OpenAI-compatible kustom (mis. Z.ai) + nama env var kuncinya.
    # Kosong = endpoint default provider (LiteLLM membaca kunci dari env
    # standar, mis. GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY).
    api_base: str = ""
    api_key_env: str = ""


@dataclass(frozen=True)
class ForecasterSpec:
    role: str
    model: str
    temperature: float = 0.3


@dataclass(frozen=True)
class ResearchSpec:
    depth: str = "light"
    providers: tuple[str, ...] = ()
    max_tool_calls: int = 10
    use_agentic_loop: bool = False


@dataclass(frozen=True)
class CostSpec:
    target_usd_per_question: float = 0.0
    season_cap_usd: float = 0.0
    questions_per_season_estimate: int = 325


@dataclass
class TierConfig:
    name: str
    description: str = ""
    enabled: bool = True
    forecasters: list[ForecasterSpec] = field(default_factory=list)
    # Rantai fallback: dicoba BERURUTAN untuk pertanyaan yang sama bila
    # forecaster utama gagal (429 / kuota habis / model 404). Model di sini
    # HARUS ada di registry dan HARUS gratis bila tier-nya gratis — tidak
    # pernah fallback ke model berbayar dari tier $0 (lihat fallback.py).
    fallback_models: list[str] = field(default_factory=list)
    researcher_model: str = ""
    summarizer_model: str = ""
    parser_model: str = ""
    research: ResearchSpec = field(default_factory=ResearchSpec)
    predictions_per_question: int = 1
    min_forecasters_to_publish: int = 1
    cost: CostSpec = field(default_factory=CostSpec)


@dataclass
class TimeBudgetConfig:
    question_open_hours: float = 3.0
    fast_path_remaining_minutes: float = 45.0
    skip_below_remaining_minutes: float = 10.0
    publish_safety_margin_minutes: float = 5.0
    max_concurrent_questions: int = 5


@dataclass
class BotConfig:
    default_tier: str
    models: dict[str, ModelSpec]
    tiers: dict[str, TierConfig]
    time_budget: TimeBudgetConfig
    comment_is_private: bool = True
    comment_max_chars: int = 8000
    community_prediction_as_input_only: bool = True
    no_manual_forecast_override: bool = True
    no_rerun_on_dislike: bool = True

    def tier(self, name: str | None = None) -> TierConfig:
        """Tier yang dipakai run ini. Default = tier termurah (free)."""
        tier_name = name or self.default_tier
        if tier_name not in self.tiers:
            raise ValueError(
                f"Tier tidak dikenal: {tier_name!r}. "
                f"Tier yang ada: {sorted(self.tiers)}"
            )
        tier = self.tiers[tier_name]
        if not tier.enabled:
            raise ValueError(
                f"Tier {tier_name!r} tidak aktif (enabled: false). "
                "Tier ini dibatalkan / belum disetujui — pilih tier lain."
            )
        return tier

    def model(self, name: str) -> ModelSpec:
        if name not in self.models:
            raise ValueError(
                f"Model tidak dikenal di registry: {name!r}. "
                f"Model yang ada: {sorted(self.models)}"
            )
        return self.models[name]

    def resolve_forecaster_models(self, tier_name: str | None = None) -> list[ModelSpec]:
        """Model-model forecaster untuk tier ini (sudah tervalidasi ada di registry)."""
        return [self.model(f.model) for f in self.tier(tier_name).forecasters]


def load_config(path: str | os.PathLike | None = None) -> BotConfig:
    """Baca config.yaml dan validasi silang (semua model tier harus ada di registry)."""
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with open(config_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    models = {
        name: ModelSpec(name=name, **spec)
        for name, spec in (raw.get("models") or {}).items()
    }

    tiers: dict[str, TierConfig] = {}
    for name, spec in (raw.get("tiers") or {}).items():
        spec = dict(spec)
        research = ResearchSpec(
            depth=spec.get("research", {}).get("depth", "light"),
            providers=tuple(spec.get("research", {}).get("providers", ())),
            max_tool_calls=spec.get("research", {}).get("max_tool_calls", 10),
            use_agentic_loop=spec.get("research", {}).get("use_agentic_loop", False),
        )
        cost = CostSpec(**spec.get("cost", {}))
        tiers[name] = TierConfig(
            name=name,
            description=spec.get("description", ""),
            enabled=spec.get("enabled", True),
            forecasters=[
                ForecasterSpec(**f) for f in spec.get("forecasters", [])
            ],
            fallback_models=list(spec.get("fallback_models", [])),
            researcher_model=spec.get("researcher_model", ""),
            summarizer_model=spec.get("summarizer_model", ""),
            parser_model=spec.get("parser_model", ""),
            research=research,
            predictions_per_question=spec.get("predictions_per_question", 1),
            min_forecasters_to_publish=spec.get(
                "min_forecasters_to_publish", 1
            ),
            cost=cost,
        )

    tb = TimeBudgetConfig(**raw.get("time_budget", {}))
    comment_cfg = raw.get("comment", {})
    compliance = raw.get("compliance", {})

    cfg = BotConfig(
        default_tier=raw.get("default_tier", "free"),
        models=models,
        tiers=tiers,
        time_budget=tb,
        comment_is_private=comment_cfg.get("is_private", True),
        comment_max_chars=comment_cfg.get("max_chars", 8000),
        community_prediction_as_input_only=compliance.get(
            "community_prediction_as_input_only", True
        ),
        no_manual_forecast_override=compliance.get(
            "no_manual_forecast_override", True
        ),
        no_rerun_on_dislike=compliance.get("no_rerun_on_dislike", True),
    )

    validate_config(cfg)
    return cfg


def validate_config(cfg: BotConfig) -> None:
    """Validasi silang: setiap model yang dipakai tier harus ada di registry,
    tier default harus ada dan aktif, dan harga tidak boleh negatif."""
    if cfg.default_tier not in cfg.tiers:
        raise ValueError(
            f"default_tier {cfg.default_tier!r} tidak ada di tiers. "
            f"Tier yang ada: {sorted(cfg.tiers)}"
        )
    if not cfg.tiers[cfg.default_tier].enabled:
        raise ValueError(
            f"default_tier {cfg.default_tier!r} tidak aktif (enabled: false)."
        )
    for name, spec in cfg.models.items():
        if spec.price_in_usd_per_1m_token < 0 or spec.price_out_usd_per_1m_token < 0:
            raise ValueError(f"Harga model {name!r} negatif.")
    for tier_name, tier in cfg.tiers.items():
        if not tier.forecasters:
            raise ValueError(f"Tier {tier_name!r} tidak punya forecaster.")
        for f in tier.forecasters:
            if f.model not in cfg.models:
                raise ValueError(
                    f"Tier {tier_name!r} memakai model {f.model!r} "
                    "yang tidak ada di registry `models`."
                )
        for role_model in (
            tier.researcher_model,
            tier.summarizer_model,
            tier.parser_model,
        ):
            if role_model and role_model not in cfg.models:
                raise ValueError(
                    f"Tier {tier_name!r} memakai model peran {role_model!r} "
                    "yang tidak ada di registry `models`."
                )
        for fb in tier.fallback_models:
            if fb not in cfg.models:
                raise ValueError(
                    f"Tier {tier_name!r} memakai model fallback {fb!r} "
                    "yang tidak ada di registry `models`."
                )
            if tier.cost.season_cap_usd == 0 and not cfg.models[fb].free_tier:
                raise ValueError(
                    f"Tier {tier_name!r} (cap $0) tidak boleh fallback ke "
                    f"model berbayar {fb!r} — rantai fallback tier gratis "
                    "hanya boleh berisi model gratis."
                )
        if tier.cost.season_cap_usd < 0:
            raise ValueError(f"season_cap_usd tier {tier_name!r} negatif.")
