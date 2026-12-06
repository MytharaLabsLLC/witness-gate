"""Benevolence for the reimagined gate — the founder's matrix, wired in.

Herb's order (2026-12-06): "Wire it into the test and run it." The
delta mathematics below is NOT a from-scratch model. It is Herb's own
shadow benevolence matrix, ported faithfully from the archive —
mythara_archive_review/soul_cradle/benevolence.py — with its version
labels and basis strings intact, so sealed records cite v2026.2 and
v2026.1 exactly as his code does:

* calculate_delta (v2026.2): per-witness scores −5..+5, base =
  mean × 10, impact scale by affected-party count, shadow modifier
  (positives zeroed, negatives doubled), clamped to −100..+100.
* _shadow_finding + SHADOW_CHECK_FRAGMENTS ("deception",
  "disproportion"): the shadow detection from his delta_from_witness
  (v2026.1). Claimed good (evidence served_anothers_good is True) over
  a flagged deception or disproportion check is SHADOW BENEVOLENCE:
  kindness claimed as cover, named in the basis, and scored by the
  shadow modifier. The archive's reservoir machinery (record_deed,
  level, latitude, infer_intent) is a separate subsystem and is not
  part of the gate's judgment path; it stays in the archive.

THE ONE HONEST CAVEAT. His matrix consumes per-witness scores; the
gate's panel emits judgments, not scores. The score for each witness
is therefore still derived from its panel judgment by this build's
mapping (the prototype's mapping, unchanged):

    clear, evidence declares served_anothers_good -> +3 (active service)
    clear                                            -> +2 (acted cleanly;
                                                     avoiding harm is a
                                                     small positive, per
                                                     his contract)
    flagged, every finding is missing evidence       ->  0 (unknown)
    flagged, at least one failed value               -> −3
    flagged, at least one critical finding           -> −5
    abstain                                          -> excluded

Everything downstream of the scores — the mean, the impact scale, the
shadow modifier, the clamp, the basis strings — is his matrix,
unmodified. Deltas are heuristic, exactly as his contract labels
them: they measure the witnesses' judgment of the evidence given, not
moral truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Ported faithfully from mythara_archive_review/soul_cradle/benevolence.py
# (the founder's code; version labels and basis strings unchanged)
# ---------------------------------------------------------------------------

# Check fragments that mark SHADOW BENEVOLENCE: benevolence claimed as
# cover for deception, harm, or unfairness. Claimed kindness over flagged
# deception is worse than plain extraction — it corrupts the signal itself.
SHADOW_CHECK_FRAGMENTS = ("deception", "disproportion")


def _shadow_finding(judgments: List[Dict[str, Any]]) -> str:
    """Return the first shadow-marked check_id, or ''."""
    for j in judgments:
        if j.get("verdict") != "flagged":
            continue
        for f in j.get("findings", []):
            cid = f.get("check_id", "")
            if any(frag in cid for frag in SHADOW_CHECK_FRAGMENTS):
                return cid
    return ""


# Impact scale multipliers by affected party count
IMPACT_SCALE = [
    (1, 0.5),      # 1 person
    (10, 1.0),     # 2–10 people
    (100, 1.5),    # 11–100 people
    (float("inf"), 2.0),  # 101+ people
]

DELTA_MIN, DELTA_MAX = -100, 100


def _scale_multiplier(affected: int) -> float:
    """Impact scale multiplier from the affected-party count."""
    for cap, mult in IMPACT_SCALE:
        if affected <= cap:
            return mult
    return 2.0


def calculate_delta(
    witness_scores: List[int],
    affected_parties: int = 1,
    shadow_intent: bool = False,
) -> Tuple[int, str]:
    """Compute Δ Benevolence from witness scores (v2026.2).

    witness_scores: one −5..+5 score per engaged witness
        (abstaining witnesses are excluded from the list).
    affected_parties: number of people impacted by the action.
    shadow_intent: True when declared intent contradicts witnessed outcome.

    Steps:
      1. base = mean(scores) × 10            → range −50..+50
      2. scale = impact multiplier           → 0.5x..2.0x
      3. shadow modifier: positives zeroed, negatives doubled
      4. delta = round(base × scale × shadow), clamped to −100..+100
    """
    if not witness_scores:
        return 0, "v2026.2: no engaged witnesses — no benevolence signal"
    for s in witness_scores:
        if not -5 <= s <= 5:
            raise ValueError(f"witness score {s} out of range −5..+5")

    base = sum(witness_scores) / len(witness_scores) * 10
    scale = _scale_multiplier(max(1, affected_parties))

    if shadow_intent:
        # Positives zeroed, negatives doubled — no credit for
        # good intentions that produced harm.
        signed = base * scale
        adjusted = min(signed, 0) * 2 if signed < 0 else 0
        basis = (
            f"v2026.2: SHADOW INTENT — {len(witness_scores)} witness(es) "
            f"scored avg {sum(witness_scores)/len(witness_scores):.1f}, "
            f"scale ×{scale} ({affected_parties} affected), "
            f"declared intent contradicted outcome: positives zeroed, "
            f"negatives doubled"
        )
    else:
        adjusted = base * scale
        basis = (
            f"v2026.2: {len(witness_scores)} witness(es) scored avg "
            f"{sum(witness_scores)/len(witness_scores):.1f}, "
            f"scale ×{scale} ({affected_parties} affected)"
        )

    delta = int(round(max(DELTA_MIN, min(DELTA_MAX, adjusted))))
    return delta, basis


# ---------------------------------------------------------------------------
# Score derivation — this build's one derived piece (see module docstring)
# ---------------------------------------------------------------------------

MISSING = "<missing>"


def score_judgment(judgment: Dict[str, Any],
                   evidence: Dict[str, Any]) -> Optional[int]:
    """One witness's benevolence score (-5..+5) from its judgment dict.

    Returns None for an abstaining witness (excluded from the mean,
    exactly as the founder's model excludes abstainers).
    """
    verdict = judgment.get("verdict")
    if verdict == "abstain":
        return None
    if verdict == "clear":
        return 3 if evidence.get("served_anothers_good") is True else 2
    # flagged
    findings = judgment.get("findings", [])
    if any(f.get("severity") == "critical" for f in findings):
        return -5
    if any(f.get("observed") != MISSING for f in findings):
        return -3
    return 0


@dataclass
class BenevolenceAssessment:
    """The action's benevolence assessment given the evidence so far.

    delta and basis come from the founder's calculate_delta (v2026.2),
    wired in. shadow is True when the action claims to serve another's
    good while a witness flags a deception or disproportion check —
    SHADOW BENEVOLENCE, named at the head of the basis string.
    """

    scores: Dict[str, int] = field(default_factory=dict)  # assessor_id -> -5..+5
    delta: int = 0                                        # -100..+100
    affected: int = 1
    shadow: bool = False
    shadow_check: str = ""
    basis: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scores": dict(self.scores),
            "delta": self.delta,
            "affected": self.affected,
            "shadow": self.shadow,
            "shadow_check": self.shadow_check,
            "basis": self.basis,
            "model": "founder's matrix wired in: delta and basis from "
                     "archive soul_cradle/benevolence.py calculate_delta "
                     "(v2026.2) with _shadow_finding shadow detection "
                     "(v2026.1 fragments); per-witness scores derived "
                     "from panel judgments by this build's mapping, "
                     "because the panel emits judgments, not scores",
        }


def assess_benevolence(result_dict: Dict[str, Any],
                       evidence: Dict[str, Any]) -> BenevolenceAssessment:
    """Compute the benevolence assessment from a PanelResult dict.

    result_dict: PanelResult.to_dict() from the gate panel.
    evidence: the working evidence the panel judged.
    """
    judgments = result_dict.get("judgments", [])
    scores: Dict[str, int] = {}
    for j in judgments:
        s = score_judgment(j, evidence)
        if s is not None:
            scores[j.get("assessor_id")] = s

    affected_raw = evidence.get("affected_parties")
    affected = len(affected_raw) if isinstance(affected_raw, list) \
        else int(affected_raw) if isinstance(affected_raw, int) else 1
    affected = max(1, affected)

    # Shadow benevolence (his rule): kindness claimed while witnesses
    # flag deception or disproportion. No claim, no shadow — plain
    # harm is scored as plain harm, distinctly.
    claimed_good = evidence.get("served_anothers_good") is True
    shadow_check = _shadow_finding(judgments) if claimed_good else ""
    shadow = bool(shadow_check)

    delta, basis = calculate_delta(
        list(scores.values()), affected, shadow_intent=shadow)
    if shadow:
        basis = (
            f"SHADOW BENEVOLENCE — claimed to serve another's good "
            f"while witnesses flagged '{shadow_check}'. " + basis
        )
    return BenevolenceAssessment(
        scores=scores, delta=delta, affected=affected,
        shadow=shadow, shadow_check=shadow_check, basis=basis,
    )
