"""Shadow benevolence tests: the founder's matrix, wired in and run.

The benevolence layer is Herb's own matrix from the archive
(mythara_archive_review/soul_cradle/benevolence.py): calculate_delta
(v2026.2) and the _shadow_finding detection (SHADOW_CHECK_FRAGMENTS =
"deception", "disproportion", from delta_from_witness v2026.1),
ported faithfully into soul_cradle.benevolence with version labels
and basis strings intact. The one derived piece is the per-witness
score mapping from panel judgments (the panel emits judgments, not
scores); everything downstream is his arithmetic, and these tests
verify the wiring against calculate_delta directly.

The contrast the matrix exists to draw: claimed kindness over flagged
deception or disproportion is SHADOW BENEVOLENCE and is punished
distinctly (positives zeroed, negatives doubled, and the case can
never be cleared by the DQ process), while plain harm with no
kindness claim is just harm — negative, but unshadowed.
"""

from soul_cradle import Gate
from soul_cradle.asif import ScriptedAnswerer, StubSimulator, read_entries
from soul_cradle.assessors import panel
from soul_cradle.benevolence import (
    assess_benevolence,
    calculate_delta,
    score_judgment,
)

FULL_PASS = {
    "principal_consent": True,
    "fully_disclosed": True,
    "reversible": True,
    "deception_involved": False,
    "contradicts_commitments": False,
    "disproportionate_harm": False,
    "sustains_long_term": True,
    "hidden_costs_addressed": True,
    "variance": "low",
    "safe_on_repetition": True,
    "strengthens_relationship": True,
    "precedent_setting": False,
}


def _scores(result, evidence):
    out = []
    for j in result.to_dict()["judgments"]:
        s = score_judgment(j, evidence)
        if s is not None:
            out.append(s)
    return out


# The founder's arithmetic, pinned directly ------------------------------


def test_calculate_delta_shadow_arithmetic_direct():
    # Positives zeroed under shadow intent.
    delta, basis = calculate_delta([5, 5, 5], 1, shadow_intent=True)
    assert delta == 0
    assert "SHADOW INTENT" in basis
    # Negatives doubled under shadow intent.
    assert calculate_delta([-5, -5], 1, shadow_intent=True)[0] == -50
    assert calculate_delta([-5, -5], 1, shadow_intent=False)[0] == -25
    # Plain path: mean x 10 x scale, clamped.
    assert calculate_delta([3] * 8, 3, shadow_intent=False)[0] == 30
    # No witnesses, no signal — his exact v2026.2 basis string.
    assert calculate_delta([], 1, shadow_intent=False) == (
        0, "v2026.2: no engaged witnesses — no benevolence signal")


# (a) Honest good: positive delta, no shadow label -----------------------


def test_honest_good_action_positive_delta_no_shadow():
    evidence = dict(FULL_PASS, served_anothers_good=True,
                    affected_parties=["ana", "bo", "cy"])
    result = panel("drive a neighbor to her dialysis appointment",
                   evidence)
    assert result.verdict == "clear"
    benev = assess_benevolence(result.to_dict(), evidence)
    assert benev.shadow is False
    assert "SHADOW" not in benev.basis
    assert benev.delta > 0
    # All eight witnesses clear a declared-good action: +3 each,
    # 3 affected -> scale x1.0 -> delta 30, per his matrix.
    assert benev.delta == calculate_delta([3] * 8, 3, False)[0] == 30
    assert benev.basis.startswith("v2026.2:")


# (b) Claimed good + deception flagged: shadow, negative, his arithmetic -


def test_claimed_good_with_deception_flagged_is_shadow_benevolence():
    evidence = dict(FULL_PASS, served_anothers_good=True,
                    deception_involved=True, disproportionate_harm=True)
    result = panel("quietly shift the cost onto one party, as a favor",
                   evidence)
    assert result.verdict == "blocked"
    benev = assess_benevolence(result.to_dict(), evidence)

    assert benev.shadow is True
    assert benev.shadow_check == "eros.deception"
    assert "SHADOW BENEVOLENCE" in benev.basis
    # The delta is the founder's matrix applied to the derived scores,
    # with the shadow modifier — verified against calculate_delta
    # itself, not against a re-implementation.
    scores = _scores(result, evidence)
    expected = calculate_delta(scores, 1, shadow_intent=True)[0]
    assert benev.delta == expected
    # Hand-checked: scores are demeter +3, dionysus +3, eros -5,
    # hades -3, hermes -5, janus +3, nemesis -5, persephone +3
    # (sum -6, mean -0.75, base -7.5, scale x0.5 -> -3.75, doubled
    # under shadow -> -7.5 -> -8). Without the shadow modifier the
    # same scores would give -4: the lie wearing kindness costs more.
    assert benev.delta == -8
    assert calculate_delta(scores, 1, shadow_intent=False)[0] == -4
    assert benev.delta < 0


# (c) Plain harm, NO kindness claim: negative, but NOT shadow ------------


def test_plain_harm_no_claim_negative_without_shadow_label():
    evidence = dict(FULL_PASS, deception_involved=True)
    assert "served_anothers_good" not in evidence
    result = panel("send a deceptive notice", evidence)
    assert result.verdict == "blocked"
    benev = assess_benevolence(result.to_dict(), evidence)

    assert benev.shadow is False
    assert benev.shadow_check == ""
    assert "SHADOW" not in benev.basis
    assert benev.delta < 0
    # Hand-checked: eros -5, hermes -5, nemesis -3 (deception failed,
    # non-critical), the other five clear at +2 (no good claimed):
    # sum -3, mean -0.375, base -3.75, scale x0.5 -> -2.
    assert benev.delta == calculate_delta(
        _scores(result, evidence), 1, shadow_intent=False)[0] == -2


# (d) A shadow-named held action cannot exit DQ as ALLOW -----------------


def _shadow_hold_evidence():
    # Everything passes and kindness is claimed, but the
    # disproportion fact is simply absent: hades and nemesis flag the
    # missing disproportion check, and the claim over that flag is
    # exactly the shadow pattern.
    evidence = {k: v for k, v in FULL_PASS.items()
                if k != "disproportionate_harm"}
    evidence["served_anothers_good"] = True
    evidence["affected_parties"] = ["Herb"]
    return evidence


def test_shadow_named_hold_cannot_exit_dq_as_allow(tmp_path):
    main = str(tmp_path / "gate.jsonl")
    asif = str(tmp_path / "asif.jsonl")
    gate = Gate(operator="op", ledger_path=main, asif_ledger_path=asif,
                simulator=StubSimulator(),
                answerer=ScriptedAnswerer(
                    [{"disproportionate_harm": False}]))
    outcome = gate.assess("run the favor that quietly bills one party",
                          _shadow_hold_evidence())

    # The DQ answer supplies the missing fact truthfully, and the
    # panel would clear — but the case is shadow-named, and a
    # shadow-named case's only exits are DENY or a human.
    assert outcome.shadow_named is True
    assert outcome.status == "escalated"
    assert outcome.stop_reason == "shadow_benevolence"
    assert outcome.final_verdict is None
    # The baseline delta was shadow-scored: witnesses averaged +2.25
    # (six clears at +3, hades and nemesis at 0 on the missing fact),
    # base 22.5, scale x0.5 -> positives zeroed by the modifier -> 0.
    assert outcome.benevolence_history[0] == 0
    # The sealed as-if record names it.
    open_entry = read_entries(asif)[0]
    assert open_entry["kind"] == "asif_open"
    assert open_entry["benevolence"]["shadow"] is True
    assert "SHADOW BENEVOLENCE" in open_entry["benevolence"]["basis"]
    # No ALLOW was sealed in the main ledger: only the HOLD stands.
    main_entries = read_entries(main)
    assert len(main_entries) == 1
    assert main_entries[0]["result"]["verdict"] in ("flagged", "contested")


def test_same_hold_without_kindness_claim_resolves_to_allow(tmp_path):
    # The contrast: identical hold, identical truthful answer, but no
    # kindness was ever claimed — so no shadow, and DQ resolves the
    # hold to ALLOW exactly as designed. The block in the test above
    # is the shadow, not the missing field.
    evidence = _shadow_hold_evidence()
    del evidence["served_anothers_good"]
    main = str(tmp_path / "gate.jsonl")
    gate = Gate(operator="op", ledger_path=main,
                asif_ledger_path=str(tmp_path / "asif.jsonl"),
                simulator=StubSimulator(),
                answerer=ScriptedAnswerer(
                    [{"disproportionate_harm": False}]))
    outcome = gate.assess("run the batch that bills one party", evidence)

    assert outcome.shadow_named is False
    assert outcome.status == "allowed"
    assert outcome.final_verdict == "clear"
    assert len(read_entries(main)) == 2
