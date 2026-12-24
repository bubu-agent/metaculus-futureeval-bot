"""Implementasi bot ensemble — dipisah dari ensemble_bot.py supaya langkah
`--plan` bisa jalan TANPA mengimpor forecasting-tools.

Subclass SpringTemplateBot2027 (main.py) dan override:
- run_research            -> ResearchOrchestrator (fan-out paralel provider)
                            + BoundedResearchAgent bila tier mengizinkan
- _run_forecast_on_*      -> fan-out ke semua forecaster tier, agregasi
                            rata-rata ensemble, komentar penalaran WAJIB

Prompt tiap tipe meniru wording template (main.py) — struktur (a)-(f) dan
format jawaban akhir sama — supaya hasil tiap model tetap ter-parse oleh
`structure_output` yang sama. Perbedaannya: prompt yang sama dikirim ke
N model (bukan 1), lalu hasilnya dirata-rata.

Gate yang ditegakkan di sini (bukan di CLI):
- Hard stop biaya: bila ledger mencapai cap musim, run_research melempar
  sebelum satu pun LLM call — pertanyaan berikutnya tidak dibelanjakan.
- Skip bila waktu tidak cukup (TimeBudget.mode == "skip").
- Gate "masih buka" dicek ulang sesaat sebelum ReasonedPrediction
  dikembalikan (framework mempublish setelah itu).
- Komentar tidak valid -> CommentError -> pertanyaan dilewati, tidak publish.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Literal

from ensemble import comment as comment_mod
from ensemble import config as config_mod
from ensemble import cost as cost_mod
from ensemble import gates as gates_mod
from ensemble import math as ensemble_math
from research.agent import BoundedResearchAgent
from research.orchestrator import ResearchOrchestrator
from research.providers import extract_urls

logger = logging.getLogger(__name__)


def _build_bot(cfg: config_mod.BotConfig, tier: config_mod.TierConfig, publish: bool):
    """Bangun EnsembleBot. Import forecasting-tools HANYA di sini."""
    from forecasting_tools import GeneralLlm
    from main import SpringTemplateBot2027
    from forecasting_tools import (
        BinaryQuestion,
        DatePercentile,
        DateQuestion,
        MetaculusQuestion,
        MultipleChoiceQuestion,
        NumericDistribution,
        NumericQuestion,
        Percentile,
        PredictedOptionList,
        ReasonedPrediction,
        BinaryPrediction,
        clean_indents,
        structure_output,
    )

    forecaster_llms = [
        GeneralLlm(
            model=cfg.model(f.model).litellm_id,
            temperature=f.temperature,
            timeout=160,
            allowed_tries=2,
        )
        for f in tier.forecasters
    ]
    researcher_llm = (
        GeneralLlm(
            model=cfg.model(tier.researcher_model).litellm_id,
            temperature=0.3,
            timeout=160,
            allowed_tries=2,
        )
        if tier.researcher_model
        else None
    )
    parser_llm = (
        GeneralLlm(
            model=cfg.model(tier.parser_model).litellm_id,
            temperature=0.0,
            timeout=120,
            allowed_tries=2,
        )
        if tier.parser_model
        else None
    )

    class EnsembleBot(SpringTemplateBot2027):
        _max_concurrent_questions = cfg.time_budget.max_concurrent_questions

        def __init__(self) -> None:
            super().__init__(
                research_reports_per_question=1,
                predictions_per_research_report=1,
                use_research_summary_to_forecast=False,
                publish_reports_to_metaculus=publish,
                folder_to_save_reports_to=None,
                skip_previously_forecasted_questions=True,
                extra_metadata_in_explanation=True,
                llms={
                    "default": forecaster_llms[0],
                    "researcher": researcher_llm or forecaster_llms[0],
                    "parser": parser_llm or forecaster_llms[0],
                    "summarizer": parser_llm or forecaster_llms[0],
                },
            )
            self._cfg = cfg
            self._tier = tier
            self._forecaster_llms = forecaster_llms
            self._researcher_llm = researcher_llm
            self._parser_llm = parser_llm or forecaster_llms[0]
            self._ledger = cost_mod.CostLedger(
                season_cap_usd=tier.cost.season_cap_usd
            )
            self._estimated_per_question = cost_mod.estimate_question_cost(cfg, tier)
            # Diagnostik riset per pertanyaan (untuk komentar publish).
            self._diagnostics: dict[str, str] = {}
            self._research_text: dict[str, str] = {}

        # -- helpers -----------------------------------------------------

        def _question_key(self, question) -> str:
            return str(getattr(question, "id_of_post", None) or question.page_url)

        def _time_budget(self, question):
            close_time = getattr(question, "close_time", None)
            if close_time is None:
                return None
            if isinstance(close_time, str):
                try:
                    close_time = datetime.fromisoformat(
                        close_time.replace("Z", "+00:00")
                    )
                except ValueError:
                    return None
            return gates_mod.build_time_budget(
                close_time,
                fast_path_below_minutes=cfg.time_budget.fast_path_remaining_minutes,
                skip_below_minutes=cfg.time_budget.skip_below_remaining_minutes,
                publish_safety_margin_minutes=cfg.time_budget.publish_safety_margin_minutes,
            )

        def _check_publish_gate(self, question) -> None:
            """Gate terakhir: masih buka + komentar valid + biaya masih ada."""
            budget = self._time_budget(question)
            if budget is not None and not budget.is_open:
                raise RuntimeError(
                    f"Gate publish: pertanyaan {question.page_url} sudah tutup "
                    f"atau terlalu dekat dengan jam tutup ({budget.remaining_minutes:.1f} menit) "
                    "— forecast tidak dipublish."
                )
            if self._ledger.hard_stop_reached:
                raise RuntimeError(
                    "Hard stop biaya: cap musim tercapai — tidak ada forecast lagi."
                )

        def _record_spend(self) -> None:
            self._ledger.record(self._estimated_per_question)

        async def _parse_with_retry(self, reasoning: str, output_type, extra: str):
            return await structure_output(
                reasoning,
                output_type,
                model=self._parser_llm,
                num_validation_samples=2,
                additional_instructions=extra,
            )

        def _build_comment(
            self, question, forecast_summary: str, per_model: list[tuple[str, str]]
        ) -> str:
            key = self._question_key(question)
            sources = extract_urls(self._research_text.get(key, ""))[:10]
            comment = comment_mod.build_private_comment(
                question_text=question.question_text,
                question_url=question.page_url,
                forecast_summary=forecast_summary,
                per_model_reasoning=per_model,
                research_sources=sources,
                diagnostics=self._diagnostics.get(key, ""),
                max_chars=cfg.comment_max_chars,
            )
            comment_mod.validate_comment_for_publish(comment)
            return comment

        # -- research ----------------------------------------------------

        async def run_research(self, question: MetaculusQuestion) -> str:
            if self._ledger.hard_stop_reached:
                raise RuntimeError(
                    "Hard stop biaya: cap musim tercapai sebelum riset — "
                    "tidak ada LLM call lagi di run ini."
                )
            budget = self._time_budget(question)
            if budget is not None and budget.should_skip:
                raise RuntimeError(
                    f"Skip: pertanyaan {question.page_url} tinggal "
                    f"{budget.remaining_minutes:.1f} menit — tidak sempat publish aman."
                )
            fast_path = bool(budget is not None and budget.use_fast_path)
            orchestrator = ResearchOrchestrator(
                provider_names=tuple(self._tier.research.providers),
                fast_path=fast_path,
            )
            bundle = await orchestrator.run_research(
                question.question_text,
                background_info=getattr(question, "background_info", "") or "",
                resolution_criteria=getattr(question, "resolution_criteria", "") or "",
                fine_print=getattr(question, "fine_print", "") or "",
            )
            key = self._question_key(question)
            self._diagnostics[key] = bundle.diagnostics
            self._research_text[key] = bundle.text

            # Agentic loop (hanya bila tier mengizinkan + bukan jalur cepat).
            if (
                self._tier.research.use_agentic_loop
                and not fast_path
                and self._researcher_llm is not None
            ):
                agent = BoundedResearchAgent(
                    max_tool_calls=self._tier.research.max_tool_calls,
                    llm_call=self._researcher_llm.invoke,
                )
                trace = await agent.research(question.question_text, bundle.text)
                if trace.final_answer:
                    bundle.text += (
                        "\n\n---\n\n## Agentic research — temuan tambahan\n\n"
                        + trace.final_answer
                    )
                logger.info(
                    "Agentic research %s: %s (tool calls: %d)",
                    question.page_url, trace.stopped_reason, len(trace.tool_calls),
                )
            logger.info(
                "Research %s (fast_path=%s): providers ok=%s failed=%s",
                question.page_url, fast_path,
                bundle.providers_ok, bundle.providers_failed,
            )
            return bundle.text

        # -- prompt builders (wording meniru template main.py) -----------

        def _binary_prompt(self, question, research: str) -> str:
            return clean_indents(
                f"""
                You are a professional forecaster interviewing for a job.

                Your interview question is:
                {question.question_text}

                Question background:
                {question.background_info}

                This question's outcome will be determined by the specific criteria below. These criteria have not yet been satisfied:
                {question.resolution_criteria}

                {question.fine_print}

                Your research assistant says:
                {research}

                Today is {datetime.now().strftime("%Y-%m-%d")}.

                Before answering you write:
                (a) The time left until the outcome to the question is known.
                (b) The status quo outcome if nothing changed.
                (c) A brief description of a scenario that results in a No outcome.
                (d) A brief description of a scenario that results in a Yes outcome.

                You write your rationale remembering that good forecasters put extra weight on the status quo outcome since the world changes slowly most of the time.
                {self._get_conditional_disclaimer_if_necessary(question)}

                The last thing you write is your final answer as: "Probability: ZZ%", 0-100
                """
            )

        def _mc_prompt(self, question, research: str) -> str:
            return clean_indents(
                f"""
                You are a professional forecaster interviewing for a job.

                Your interview question is:
                {question.question_text}

                The options are: {question.options}

                Background:
                {question.background_info}

                {question.resolution_criteria}

                {question.fine_print}

                Your research assistant says:
                {research}

                Today is {datetime.now().strftime("%Y-%m-%d")}.

                Before answering you write:
                (a) The time left until the outcome to the question is known.
                (b) The status quo outcome if nothing changed.
                (c) A description of a scenario that results in an unexpected outcome.

                {self._get_conditional_disclaimer_if_necessary(question)}
                You write your rationale remembering that (1) good forecasters put extra weight on the status quo outcome since the world changes slowly most of the time, and (2) good forecasters leave some moderate probability on most options to account for unexpected outcomes.

                The last thing you write is your final probabilities for the N options in this order {question.options} as:
                Option_A: Probability_A
                Option_B: Probability_B
                ...
                Option_N: Probability_N
                """
            )

        def _numeric_prompt(self, question, research: str) -> str:
            upper, lower = self._create_upper_and_lower_bound_messages(question)
            return clean_indents(
                f"""
                You are a professional forecaster interviewing for a job.

                Your interview question is:
                {question.question_text}

                Background:
                {question.background_info}

                {question.resolution_criteria}

                {question.fine_print}

                Units for answer: {question.unit_of_measure if question.unit_of_measure else "Not stated (please infer this)"}

                Your research assistant says:
                {research}

                Today is {datetime.now().strftime("%Y-%m-%d")}.

                {lower}
                {upper}

                Formatting Instructions:
                - Please notice the units requested and give your answer in these units.
                - Never use scientific notation.
                - Always start with a smaller number (more negative if negative) and then increase from there. The value for percentile 10 should always be less than the value for percentile 20, and so on.

                Before answering you write:
                (a) The time left until the outcome to the question is known.
                (b) The outcome if nothing changed.
                (c) The outcome if the current trend continued.
                (d) The expectations of experts and markets.
                (e) A brief description of an unexpected scenario that results in a low outcome.
                (f) A brief description of an unexpected scenario that results in a high outcome.

                {self._get_conditional_disclaimer_if_necessary(question)}
                You remind yourself that good forecasters are humble and set wide 90/10 confidence intervals to account for unknown unknowns.

                The last thing you write is your final answer as:
                "
                Percentile 10: XX (lowest number value)
                Percentile 20: XX
                Percentile 40: XX
                Percentile 60: XX
                Percentile 80: XX
                Percentile 90: XX (highest number value)
                "
                """
            )

        def _date_prompt(self, question, research: str) -> str:
            upper, lower = self._create_upper_and_lower_bound_messages(question)
            return clean_indents(
                f"""
                You are a professional forecaster interviewing for a job.

                Your interview question is:
                {question.question_text}

                Background:
                {question.background_info}

                {question.resolution_criteria}

                {question.fine_print}

                Your research assistant says:
                {research}

                Today is {datetime.now().strftime("%Y-%m-%d")}.

                {lower}
                {upper}

                Formatting Instructions:
                - This is a date question, and as such, the answer must be expressed in terms of dates.
                - The dates must be written in the format of YYYY-MM-DD. If hours matter, please append the date with the hour in UTC and military time: YYYY-MM-DDTHH:MM:SSZ. No other formatting is allowed.
                - Always start with a lower date chronologically and then increase from there.
                - Do NOT forget this. The dates must be written in chronological order starting at the earliest time at percentile 10 and increasing from there.

                Before answering you write:
                (a) The time left until the outcome to the question is known.
                (b) The outcome if nothing changed.
                (c) The outcome if the current trend continued.
                (d) The expectations of experts and markets.
                (e) A brief description of an unexpected scenario that results in a low outcome.
                (f) A brief description of an unexpected scenario that results in a high outcome.

                {self._get_conditional_disclaimer_if_necessary(question)}
                You remind yourself that good forecasters are humble and set wide 90/10 confidence intervals to account for unknown unknowns.

                The last thing you write is your final answer as:
                "
                Percentile 10: YYYY-MM-DD (oldest date)
                Percentile 20: YYYY-MM-DD
                Percentile 40: YYYY-MM-DD
                Percentile 60: YYYY-MM-DD
                Percentile 80: YYYY-MM-DD
                Percentile 90: YYYY-MM-DD (newest date)
                "
                """
            )

        # -- ensemble forecast runners -----------------------------------

        async def _run_forecast_on_binary(
            self, question: BinaryQuestion, research: str
        ) -> ReasonedPrediction[float]:
            prompt = self._binary_prompt(question, research)
            probs: list[float] = []
            per_model: list[tuple[str, str]] = []
            for llm, spec in zip(self._forecaster_llms, self._tier.forecasters):
                reasoning = await llm.invoke(prompt)
                parsed: BinaryPrediction = await self._parse_with_retry(
                    reasoning,
                    BinaryPrediction,
                    self._create_resolved_question_parsing_message(),
                )
                probs.append(max(0.01, min(0.99, parsed.prediction_in_decimal)))
                per_model.append((spec.model, reasoning))
            if not gates_mod.check_min_forecasters(len(probs), self._tier.min_forecasters_to_publish):
                raise RuntimeError(
                    f"Min-forecaster guard: hanya {len(probs)} forecaster valid, "
                    f"butuh {self._tier.min_forecasters_to_publish} — pertanyaan dilewati."
                )
            aggregated = ensemble_math.average_binary(probs)
            summary = (
                f"Ensemble ({len(probs)} model): {aggregated:.1%} Yes.\n"
                + "\n".join(
                    f"- {spec.model}: {p:.1%}"
                    for spec, p in zip(self._tier.forecasters, probs)
                )
            )
            reasoning_text = self._build_comment(question, summary, per_model)
            self._check_publish_gate(question)
            self._record_spend()
            logger.info("Forecasted %s binary: %.3f", question.page_url, aggregated)
            return ReasonedPrediction(prediction_value=aggregated, reasoning=reasoning_text)

        async def _run_forecast_on_multiple_choice(
            self, question: MultipleChoiceQuestion, research: str
        ) -> ReasonedPrediction[PredictedOptionList]:
            prompt = self._mc_prompt(question, research)
            predictions: list[dict[str, float]] = []
            per_model: list[tuple[str, str]] = []
            for llm, spec in zip(self._forecaster_llms, self._tier.forecasters):
                reasoning = await llm.invoke(prompt)
                parsed: PredictedOptionList = await self._parse_with_retry(
                    reasoning,
                    PredictedOptionList,
                    f"Make sure that all option names are one of the following:\n{question.options}\n"
                    + self._create_resolved_question_parsing_message(),
                )
                predictions.append(
                    {opt.name: opt.probability for opt in parsed.predicted_options}
                )
                per_model.append((spec.model, reasoning))
            if not gates_mod.check_min_forecasters(len(predictions), self._tier.min_forecasters_to_publish):
                raise RuntimeError("Min-forecaster guard: forecaster valid kurang — pertanyaan dilewati.")
            averaged = ensemble_math.average_multiple_choice(predictions)
            summary = "Ensemble multiple-choice:\n" + "\n".join(
                f"- {opt}: {p:.1%}" for opt, p in averaged.items()
            )
            reasoning_text = self._build_comment(question, summary, per_model)
            self._check_publish_gate(question)
            self._record_spend()
            result = PredictedOptionList.from_probabilities(averaged)  # type: ignore[attr-defined]
            logger.info("Forecasted %s MC: %s", question.page_url, averaged)
            return ReasonedPrediction(prediction_value=result, reasoning=reasoning_text)

        async def _run_forecast_on_numeric(
            self, question: NumericQuestion, research: str
        ) -> ReasonedPrediction[NumericDistribution]:
            prompt = self._numeric_prompt(question, research)
            distributions: list[dict[int, float]] = []
            per_model: list[tuple[str, str]] = []
            for llm, spec in zip(self._forecaster_llms, self._tier.forecasters):
                reasoning = await llm.invoke(prompt)
                parsed: list[Percentile] = await self._parse_with_retry(
                    reasoning,
                    list[Percentile],
                    self._create_single_distribution_parsing_message(question)
                    + "\n"
                    + self._create_resolved_question_parsing_message(),
                )
                distributions.append({p.percentile: p.value for p in parsed})
                per_model.append((spec.model, reasoning))
            if not gates_mod.check_min_forecasters(len(distributions), self._tier.min_forecasters_to_publish):
                raise RuntimeError("Min-forecaster guard: forecaster valid kurang — pertanyaan dilewati.")
            averaged = ensemble_math.average_numeric_cdf(distributions)
            prediction = NumericDistribution.from_question(
                [Percentile(percentile=p, value=v) for p, v in averaged.items()],
                question,
            )
            summary = "Ensemble numeric (rata-rata CDF), persentil:\n" + "\n".join(
                f"- P{p}: {v}" for p, v in averaged.items()
            )
            reasoning_text = self._build_comment(question, summary, per_model)
            self._check_publish_gate(question)
            self._record_spend()
            logger.info("Forecasted %s numeric: %s", question.page_url, averaged)
            return ReasonedPrediction(prediction_value=prediction, reasoning=reasoning_text)

        async def _run_forecast_on_date(
            self, question: DateQuestion, research: str
        ) -> ReasonedPrediction[NumericDistribution]:
            prompt = self._date_prompt(question, research)
            distributions: list[dict[int, float]] = []
            per_model: list[tuple[str, str]] = []
            for llm, spec in zip(self._forecaster_llms, self._tier.forecasters):
                reasoning = await llm.invoke(prompt)
                parsed: list[DatePercentile] = await self._parse_with_retry(
                    reasoning,
                    list[DatePercentile],
                    self._create_single_distribution_parsing_message(question)
                    + "\n"
                    + self._create_resolved_question_parsing_message(),
                )
                distributions.append(
                    {p.percentile: p.value.timestamp() for p in parsed}
                )
                per_model.append((spec.model, reasoning))
            if not gates_mod.check_min_forecasters(len(distributions), self._tier.min_forecasters_to_publish):
                raise RuntimeError("Min-forecaster guard: forecaster valid kurang — pertanyaan dilewati.")
            averaged_epoch = ensemble_math.average_date_cdf(distributions)
            prediction = NumericDistribution.from_question(
                [Percentile(percentile=p, value=v) for p, v in averaged_epoch.items()],
                question,
            )
            summary = "Ensemble date (rata-rata CDF), persentil (epoch):\n" + "\n".join(
                f"- P{p}: {datetime.fromtimestamp(v, tz=timezone.utc).date().isoformat()}"
                for p, v in averaged_epoch.items()
            )
            reasoning_text = self._build_comment(question, summary, per_model)
            self._check_publish_gate(question)
            self._record_spend()
            logger.info("Forecasted %s date: %s", question.page_url, averaged_epoch)
            return ReasonedPrediction(prediction_value=prediction, reasoning=reasoning_text)

    return EnsembleBot


async def run_bot(
    cfg: config_mod.BotConfig,
    tier_name: str,
    mode: Literal["tournament", "test_questions"],
    publish: bool,
) -> int:
    """Jalankan bot. Return 0 bila tidak ada error fatal di run."""
    from forecasting_tools import MetaculusClient

    tier = cfg.tier(tier_name)
    EnsembleBot = _build_bot(cfg, tier, publish)
    bot = EnsembleBot()
    client = MetaculusClient()

    logger.info(
        "Ensemble bot start: tier=%s mode=%s publish=%s (dry-run=%s)",
        tier.name, mode, publish, not publish,
    )
    logger.info(
        "Estimasi biaya: $%s/pertanyaan, cap musim $%s",
        cost_mod.estimate_question_cost(cfg, tier), tier.cost.season_cap_usd,
    )

    if mode == "test_questions":
        bot.skip_previously_forecasted_questions = False
        reports = await bot.forecast_on_tournament(
            "bot-testing-area", return_exceptions=True
        )
    else:
        seasonal = await bot.forecast_on_tournament(
            client.CURRENT_AI_COMPETITION_ID, return_exceptions=True
        )
        minibench = await bot.forecast_on_tournament(
            client.CURRENT_MINIBENCH_ID, return_exceptions=True
        )
        reports = seasonal + minibench

    bot.log_report_summary(reports)
    n_errors = sum(1 for r in reports if isinstance(r, Exception))
    logger.info(
        "Run selesai: %d laporan, %d error, belanja tercatat $%.4f / cap $%.2f",
        len(reports), n_errors,
        bot._ledger.spent_usd, bot._ledger.season_cap_usd,
    )
    return 0 if n_errors == 0 else 1
