"""Why a calorie or protein target is proposed, as a fixed text from its typed reason (P9.7,
ADR 0047). No model writes it, and nothing leaves for it: the reason holds every number already,
and a wrong word about food can do harm.

It is the same in every tone. It says what each limit holds, never whom a limit is for: the one for
a low BMI reads that the target is not below the estimate, as ADR 0046 has it under "No reason is
given for silence". What the goal alone would ask for (`aimed_kcal`) is not shown.
"""

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from trainsync.core.settings import BotLang
from trainsync.modules.body.keys import round_value
from trainsync.modules.coach.packs import NEUTRAL_TEXTS, NeutralKey
from trainsync.modules.proposals.nutrition.changes import (
    EnergyTargetReason,
    KcalTargetChanged,
    Limit,
    NutritionReason,
    ProposedTarget,
    ProteinTargetChanged,
    ProteinTargetReason,
)
from trainsync.modules.proposals.nutrition.targets import (
    LEAST_OF_TDEE,
    MAX_LOSS,
    MOST_OF_TDEE,
    STEP,
)


def targets_text(
    changes: Sequence[ProposedTarget], reasons: Sequence[NutritionReason], lang: BotLang
) -> str:
    """One paragraph per target, the calories before the protein."""
    texts = _Texts(lang)
    paragraphs = []
    for proposed in changes:
        match proposed.change, reasons[proposed.reason]:
            case KcalTargetChanged() as change, EnergyTargetReason() as reason:
                paragraphs.append(texts.calories(change, reason))
            case ProteinTargetChanged() as change, ProteinTargetReason() as reason:
                paragraphs.append(texts.protein(change, reason))
    return "\n\n".join(paragraphs)


class _Texts:
    def __init__(self, lang: BotLang) -> None:
        self._lang = lang

    def calories(self, change: KcalTargetChanged, reason: EnergyTargetReason) -> str:
        # The distance is taken between the numbers as they are shown.
        estimate = _whole(reason.tdee_kcal)
        distance = change.after - estimate
        numbers = {"estimate": f"{estimate} kcal", "target": f"{change.after} kcal"}
        if distance == 0:
            target = self._say(NeutralKey.TARGET_SAME, **numbers)
        else:
            key = NeutralKey.TARGET_BELOW if distance < 0 else NeutralKey.TARGET_ABOVE
            target = self._say(key, **numbers, distance=f"{abs(distance)} kcal")
        return " ".join(
            (
                self._say(NeutralKey.TARGET_BASIS),
                target,
                *(self._limit(limit, change, reason) for limit in reason.limits),
                self._say(NeutralKey.TARGET_LOG_GAPS),
            )
        )

    def protein(self, change: ProteinTargetChanged, reason: ProteinTargetReason) -> str:
        return self._say(
            NeutralKey.TARGET_PROTEIN,
            target=f"{change.after} g",
            low=f"{self._number(reason.low_g)} g",
            high=f"{self._number(reason.high_g)} g",
            counted=f"{self._number(reason.weight_kg)} kg",
        )

    def _limit(self, limit: Limit, change: KcalTargetChanged, reason: EnergyTargetReason) -> str:
        match limit:
            case "bmr":
                return self._say(NeutralKey.TARGET_LIMIT_BMR, value=_kcal(reason.bmr_kcal))
            case "least_intake":
                return self._say(NeutralKey.TARGET_LIMIT_LEAST_INTAKE)
            case "deficit":
                return self._say(
                    NeutralKey.TARGET_LIMIT_DEFICIT, percent=_whole(100 * (1 - LEAST_OF_TDEE))
                )
            case "weekly_loss":
                most = round_value(MAX_LOSS * reason.trend_kg)
                return self._say(
                    NeutralKey.TARGET_LIMIT_WEEKLY_LOSS, value=f"{self._number(most)} kg"
                )
            case "no_deficit":
                return self._say(NeutralKey.TARGET_LIMIT_NO_DEFICIT)
            case "surplus":
                return self._say(
                    NeutralKey.TARGET_LIMIT_SURPLUS, percent=_whole(100 * (MOST_OF_TDEE - 1))
                )
            case "step":
                return self._step(change, reason)

    def _step(self, change: KcalTargetChanged, reason: EnergyTargetReason) -> str:
        """The step gives way to a floor or the ceiling, and then the target moved by more."""
        step = _kcal(STEP)
        base = reason.mean_intake_kcal if change.before is None else Decimal(change.before)
        if abs(change.after - base) > STEP:
            return self._say(NeutralKey.TARGET_LIMIT_STEP_PASSED, step=step)
        if change.before is None:
            return self._say(NeutralKey.TARGET_LIMIT_FIRST_STEP, step=step, logged=_kcal(base))
        return self._say(NeutralKey.TARGET_LIMIT_STEP, step=step, before=_kcal(base))

    def _say(self, key: NeutralKey, **fields: object) -> str:
        return NEUTRAL_TEXTS[self._lang][key].format(**fields)

    def _number(self, value: Decimal) -> str:
        """Without zeros at the end, and with the language's mark."""
        text = f"{value.normalize():f}"
        return text.replace(".", ",") if self._lang == "tr" else text


def _whole(value: Decimal) -> int:
    return int(value.to_integral_value(ROUND_HALF_UP))


def _kcal(value: Decimal) -> str:
    return f"{_whole(value)} kcal"
