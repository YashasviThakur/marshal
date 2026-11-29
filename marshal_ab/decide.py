"""Decide: when is a result real, and where should traffic go next.

Flagsmith's interval is a fixed-sample one: look at it every day and it will call roughly one A/A test in
four a winner. Marshal's verdict uses an always-valid confidence sequence instead (a mixture sequential
probability ratio test, normal prior on the lift), so checking continuously is legitimate. The allocation
is Thompson sampling: each variant gets the share of traffic equal to the probability that it is the best.
"""
import math
import random
from dataclasses import dataclass

from .stats import VariantStats

DEFAULT_TAU = 0.2  # prior spread of the relative lift: effects of +-20% are plausible, +-200% are not


@dataclass(frozen=True)
class Verdict:
    lift: float
    low: float
    high: float

    @property
    def state(self) -> str:
        return "winner" if self.low > 0 else "loser" if self.high < 0 else "undecided"


def running(v: "Verdict | None", past: list[tuple[float, float]]) -> "Verdict | None":
    """The confidence sequence holds at every look at once, so the overlap of this experiment's intervals so far is a
    valid interval too, and a verdict once called stays called (the overlap excludes zero exactly when some earlier
    look's interval did, so the error rate is unchanged). Intervals that do not overlap mean the data changed under the
    model: show the latest one then."""
    if v is None or not past:
        return v
    low, high = max(v.low, *(p[0] for p in past)), min(v.high, *(p[1] for p in past))
    return Verdict(v.lift, low, high) if low <= high else v


def confidence_sequence(control: VariantStats, treatment: VariantStats, alpha: float = 0.05,
                        tau: float = DEFAULT_TAU) -> Verdict | None:
    """Interval for the relative lift that holds at every sample size at once, with error rate alpha.

    Built on the log of the rate ratio. On the lift scale itself the delta-method error grows with the ratio, so a
    treatment with no effect was called a loser in 4.8% of 400 A/A runs (40 looks) and a winner in none, and real
    winners needed more evidence than real losers. The point estimate is unchanged: Flagsmith's lift is ratio - 1."""
    if control.n < 2 or treatment.n < 2 or control.mean <= 0 or treatment.mean <= 0:
        return None
    v = treatment.variance / (treatment.n * treatment.mean ** 2) + control.variance / (control.n * control.mean ** 2)
    if v == 0:
        return None
    t2 = tau * tau
    radius = math.sqrt(v * (v + t2) / t2 * (2 * math.log(1 / alpha) + math.log((v + t2) / v)))
    log_ratio = math.log(treatment.mean / control.mean)
    return Verdict(treatment.mean / control.mean - 1, math.exp(log_ratio - radius) - 1, math.exp(log_ratio + radius) - 1)


def win_probabilities(arms: dict[str, VariantStats], *, occurrence: bool, lower_is_better: bool = False,
                      draws: int = 20000, rng: random.Random | None = None) -> dict[str, float]:
    """P(variant is the best), by sampling each variant's posterior mean (Beta for conversions, normal else)."""
    rng = rng or random.Random()
    sign = -1 if lower_is_better else 1
    wins = dict.fromkeys(arms, 0)
    for _ in range(draws):
        wins[max(arms, key=lambda v: sign * _draw(arms[v], occurrence, rng))] += 1
    return {v: c / draws for v, c in wins.items()}


def _draw(a: VariantStats, occurrence: bool, rng: random.Random) -> float:
    if occurrence:
        return rng.betavariate(1 + a.sum, 1 + a.n - a.sum)
    return rng.gauss(a.mean, math.sqrt(a.variance / a.n))


def expected_loss(arms: dict[str, VariantStats], *, occurrence: bool, lower_is_better: bool = False,
                  draws: int = 20000, rng: random.Random | None = None) -> dict[str, float]:
    """What shipping each variant costs on average if it is not the best: E[best mean - its mean], in the metric's own
    units (conversion-rate points for a conversion metric). Small when either the evidence or the stakes are small."""
    rng = rng or random.Random()
    sign = -1 if lower_is_better else 1
    loss = dict.fromkeys(arms, 0.0)
    for _ in range(draws):
        x = {v: sign * _draw(a, occurrence, rng) for v, a in arms.items()}
        top = max(x.values())
        for v in arms:
            loss[v] += top - x[v]
    return {v: s / draws for v, s in loss.items()}


def identities_to_decide(control: VariantStats, treatment: VariantStats, alpha: float = 0.05,
                         limit: float = 64.0) -> int | None:
    """More identities (both arms together, in today's proportions) before the confidence sequence calls the result,
    if the rates measured so far hold. 0 when it is already called; None when not within `limit` times today's sample
    (no effect, or one too small for this traffic to ever show)."""
    def called(k: float) -> bool:
        v = confidence_sequence(*(VariantStats(a.n * k, a.sum * k, a.sum_squares * k) for a in (control, treatment)),
                                alpha)
        return v is not None and v.state != "undecided"

    if called(1):
        return 0
    if not called(limit):
        return None
    lo, hi = 1.0, limit
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if called(mid) else (mid, hi)
    return math.ceil((hi - 1) * (control.n + treatment.n))


def allocate(wins: dict[str, float], current: dict[str, float], *, floor: float = 0.10, holdback: float = 0.20,
             max_step: float = 0.10) -> dict[str, float]:
    """Next traffic split. Every variant keeps at least `floor`; `holdback` of traffic stays evenly split so a
    clean comparison always exists; no variant moves more than `max_step` in one update."""
    k = len(wins)
    target = {v: holdback / k + (1 - holdback) * (floor + (1 - k * floor) * w) for v, w in wins.items()}
    delta = {v: target[v] - current[v] for v in wins}
    scale = min(1.0, max_step / max(abs(d) for d in delta.values())) if any(delta.values()) else 1.0
    return {v: current[v] + scale * delta[v] for v in wins}


def percentages(split: dict[str, float], control: str = "control") -> dict[str, int]:
    """Whole-number treatment percentages; control takes whatever is left, as in Flagsmith."""
    return {v: round(s * 100) for v, s in split.items() if v != control}


def credibly_worse(control: VariantStats, treatment: VariantStats, lower_is_better: bool, alpha: float = 0.05) -> bool:
    """Always-valid test on the plain difference of means (the prior is 0.25 control standard deviations). A relative
    lift is useless for a rare event: with 18 errors in control its interval spans zero even at a 6x jump."""
    v = control.variance / control.n + treatment.variance / treatment.n
    t2 = (0.25 ** 2) * control.variance
    if v == 0 or t2 == 0:
        return False
    radius = math.sqrt(v * (v + t2) / t2 * (2 * math.log(1 / alpha) + math.log((v + t2) / v)))
    diff = treatment.mean - control.mean
    return diff - radius > 0 if lower_is_better else diff + radius < 0


def guardrail_breaches(guardrails, stats: dict, control: str = "control") -> list[str]:
    """Guardrail metrics (anything after the steering metric) on which a variant is credibly worse than control."""
    return [f"{g.event} on {v}" for g in guardrails for v in stats[g.id] if v != control
            and credibly_worse(stats[g.id][control], stats[g.id][v], g.lower_is_better)]
