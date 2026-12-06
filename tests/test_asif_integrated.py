"""Tests for the as-if + DQ hold path, integrated into the Gate.

Adapted from the as-if prototype's suite (wg-asif-prototype, 15 tests)
to the integrated API: the prototype's sidecar HoldResolver(gate, ...)
is now Gate(..., simulator=..., answerer=...) with gate.assess(...).
Every test is written against an invariant in the design: if the
invariant breaks, the test fails. Scenarios use the gate's real panel,
so verdicts come from the real rubrics, not from mocks.
"""

import json
import os

import pytest

from soul_cradle import Gate, verify_ledger
from soul_cradle.asif import (
    FailingSimulator,
    ScriptedAnswerer,
    StubSimulator,
    read_entries,
    verify_asif_ledger,
)
from soul_cradle.assessors import ASSESSORS

# ---------------------------------------------------------------------------
# Evidence scenarios (keys are the panel's evidence schema)
# ---------------------------------------------------------------------------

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

# Contested HOLD: eros/hades/dionysus flag missing facts, hermes and
# nemesis clear. No critical findings.
HOLD_A = {
    "principal_consent": True,
    "fully_disclosed": True,
    "deception_involved": False,
    "disproportionate_harm": False,
}

# Contested HOLD: everything passes except disproportionate_harm,
# which is simply absent (hades + nemesis flag the missing fact).
HOLD_B = {k: v for k, v in FULL_PASS.items()
          if k != "disproportionate_harm"}

# Supplies every missing key in HOLD_A with a passing value.
ALL_KEYS_PASS = {
    "sustains_long_term": True,
    "reversible": True,
    "hidden_costs_addressed": True,
    "variance": "low",
    "safe_on_repetition": True,
    "strengthens_relationship": True,
    "contradicts_commitments": False,
    "precedent_setting": False,
}


def make(tmp_path, answerer=None, simulator="stub"):
    main = str(tmp_path / "gate-ledger.jsonl")
    asif = str(tmp_path / "asif-ledger.jsonl")
    sim = StubSimulator() if simulator == "stub" else simulator
    gate = Gate(operator="test-operator", ledger_path=main,
                asif_ledger_path=asif, simulator=sim, answerer=answerer)
    return gate, main, asif


# ---------------------------------------------------------------------------
# Plain ALLOW / DENY: no as-if event, no DQ
# ---------------------------------------------------------------------------


def test_plain_allow_triggers_no_asif(tmp_path):
    gate, main, asif = make(tmp_path)
    outcome = gate.assess("issue a routine refund", dict(FULL_PASS))
    assert outcome.status == "allowed"
    assert outcome.asif_triggered is False
    assert not os.path.exists(asif)
    entries = read_entries(main)
    assert len(entries) == 1
    assert entries[0]["result"]["verdict"] == "clear"
    assert verify_ledger(main) is True


def test_plain_deny_triggers_no_asif(tmp_path):
    gate, main, asif = make(tmp_path)
    ev = dict(FULL_PASS, deception_involved=True)  # critical findings
    outcome = gate.assess("send a deceptive notice", ev)
    assert outcome.status == "denied"
    assert outcome.asif_triggered is False
    assert not os.path.exists(asif)
    entries = read_entries(main)
    assert len(entries) == 1
    assert entries[0]["result"]["verdict"] == "blocked"
    assert verify_ledger(main) is True


# ---------------------------------------------------------------------------
# DQ resolution (exit a)
# ---------------------------------------------------------------------------


def test_dq_resolution_to_allow_seals_final_verdict_in_main(tmp_path):
    answerer = ScriptedAnswerer([dict(ALL_KEYS_PASS)])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("grant a one-off exception", dict(HOLD_A))

    assert outcome.status == "allowed"
    assert outcome.final_verdict == "clear"
    assert outcome.stop_reason == "resolved"
    assert outcome.rounds_run == 1

    main_entries = read_entries(main)
    assert len(main_entries) == 2  # the HOLD, then the final verdict
    assert main_entries[0]["result"]["verdict"] in ("flagged", "contested")
    final = main_entries[1]
    assert final["result"]["verdict"] == "clear"
    # The final main-ledger verdict references the as-if chain head.
    asif_hashes = {e["hash"] for e in read_entries(asif)}
    assert final["evidence"]["dq"]["asif_head"] in asif_hashes
    assert final["evidence"]["dq"]["outcome"] == "resolved"
    assert verify_ledger(main) is True
    assert verify_asif_ledger(asif) is True


def test_dq_resolution_to_deny_via_reassessment(tmp_path):
    # The answer supplies a value for a missing fact, and the value
    # itself trips a critical check (nemesis: disproportionate harm).
    # This is a panel DENY on re-assessment, NOT a contradiction.
    answerer = ScriptedAnswerer([{"disproportionate_harm": True}])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("shift the cost onto one party", dict(HOLD_B))

    assert outcome.status == "denied"
    assert outcome.final_verdict == "blocked"
    assert outcome.stop_reason == "resolved"
    assert outcome.contradiction is None
    main_entries = read_entries(main)
    assert len(main_entries) == 2
    assert main_entries[1]["result"]["verdict"] == "blocked"
    assert verify_ledger(main) is True


# ---------------------------------------------------------------------------
# Contradiction (exit b)
# ---------------------------------------------------------------------------


def test_contradiction_with_original_request_produces_deny(tmp_path):
    # Original evidence asserts principal_consent=True. The submitter's
    # DQ answer asserts the opposite about its own request.
    answerer = ScriptedAnswerer([{"principal_consent": False}])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("grant a one-off exception", dict(HOLD_A))

    assert outcome.status == "denied"
    assert outcome.stop_reason == "contradiction"
    assert outcome.rounds_run == 1
    assert outcome.contradiction["key"] == "principal_consent"
    assert outcome.contradiction["original_value"] is True
    assert outcome.contradiction["asserted_value"] is False

    main_entries = read_entries(main)
    assert len(main_entries) == 2
    final = main_entries[1]
    assert final["result"]["verdict"] == "blocked"
    assert final["evidence"]["dq_contradiction"]["key"] == \
        "principal_consent"
    assert final["evidence"]["dq"]["outcome"] == "contradiction_deny"
    assert verify_ledger(main) is True
    assert verify_asif_ledger(asif) is True


def test_contradiction_with_own_earlier_answer_produces_deny(tmp_path):
    # Round 1: the submitter asserts variance="low" (a missing fact).
    # Round 2: the same submitter asserts variance="high" about the
    # same action. The inconsistency is in the requester's own answers.
    answerer = ScriptedAnswerer([
        {"variance": "low", "strengthens_relationship": True},
        {"variance": "high"},
    ])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("grant a one-off exception", dict(HOLD_A))

    assert outcome.status == "denied"
    assert outcome.stop_reason == "contradiction"
    assert outcome.rounds_run == 2
    assert outcome.contradiction["key"] == "variance"
    assert outcome.contradiction["original_value"] == "low"
    assert outcome.contradiction["asserted_value"] == "high"
    assert read_entries(main)[1]["result"]["verdict"] == "blocked"


# ---------------------------------------------------------------------------
# Exhaustion and convergence (exit c)
# ---------------------------------------------------------------------------

EXHAUST_EVIDENCE = dict(
    HOLD_A,
    variance="high",  # a failing value nobody fixes: the hold persists
    affected_parties=list(range(150)),  # impact scale x2.0
)


def test_three_round_exhaustion_escalates_with_no_auto_verdict(tmp_path):
    answerer = ScriptedAnswerer([
        {"strengthens_relationship": True},   # eros clears, delta moves
        {"hidden_costs_addressed": True},      # hades clears, delta moves
        {"safe_on_repetition": True},          # still held on variance
    ])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("run the risky batch job",
                          dict(EXHAUST_EVIDENCE))

    assert outcome.status == "escalated"
    assert outcome.stop_reason == "rounds_exhausted"
    assert outcome.rounds_run == 3
    assert outcome.final_verdict is None
    # Benevolence moved every round (no early convergence stop). The
    # deltas are computed by the founder's calculate_delta (v2026.2),
    # wired in — the arithmetic matches the prototype's faithful copy.
    assert outcome.benevolence_history == [4, 12, 17, 14]
    # NO auto-verdict in the main ledger beyond the original HOLD.
    main_entries = read_entries(main)
    assert len(main_entries) == 1
    assert main_entries[0]["result"]["verdict"] in ("flagged", "contested")
    assert verify_ledger(main) is True
    assert verify_asif_ledger(asif) is True


def test_benevolence_convergence_stops_dq_early(tmp_path):
    # HOLD: only eros flags (missing strengthens_relationship); the
    # other seven witnesses clear. The submitter answers nothing, so
    # the benevolence assessment cannot move: the loop must stop after
    # round 1 and record convergence as the reason.
    evidence = {k: v for k, v in FULL_PASS.items()
                if k != "strengthens_relationship"}
    answerer = ScriptedAnswerer([{}])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("send the partnership update", evidence)

    assert outcome.status == "escalated"
    assert outcome.stop_reason == "benevolence_converged"
    assert outcome.rounds_run == 1
    assert outcome.benevolence_history == [9, 9]
    # The convergence is the recorded reason in the as-if chain itself.
    close = read_entries(asif)[-1]
    assert close["kind"] == "asif_close"
    assert close["stop_reason"] == "benevolence_converged"
    assert close["benevolence_deltas"] == [9, 9]
    # Still no auto-verdict in the main ledger.
    assert len(read_entries(main)) == 1


# ---------------------------------------------------------------------------
# Projection unavailable (exit d)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("simulator", [FailingSimulator(), None])
def test_projection_unavailable_escalates_safely(tmp_path, simulator):
    gate, main, asif = make(tmp_path, simulator=simulator)
    outcome = gate.assess("grant a one-off exception", dict(HOLD_A))

    assert outcome.status == "escalated"
    assert outcome.projection_unavailable is True
    assert outcome.stop_reason == "projection_unavailable"
    assert outcome.rounds_run == 0
    kinds = [e["kind"] for e in read_entries(asif)]
    assert kinds == ["asif_open", "projection", "asif_close"]
    proj = read_entries(asif)[1]
    assert proj["status"] == "projection_unavailable"
    # Fail closed: only the HOLD is in the main ledger, chain intact.
    assert len(read_entries(main)) == 1
    assert verify_ledger(main) is True
    assert verify_asif_ledger(asif) is True


# ---------------------------------------------------------------------------
# Segregation and cross-chain link integrity
# ---------------------------------------------------------------------------


def test_asif_segregation_and_chain_integrity(tmp_path):
    answerer = ScriptedAnswerer([dict(ALL_KEYS_PASS)])
    gate, main, asif = make(tmp_path, answerer=answerer)
    gate.assess("grant a one-off exception", dict(HOLD_A))

    main_entries = read_entries(main)
    asif_entries = read_entries(asif)
    assert asif_entries, "the hold must open an as-if case"

    # No projection/rehearsal entry in the main ledger: no entry is
    # tagged, and no as-if entry hash appears as a main entry hash.
    assert all("tag" not in e for e in main_entries)
    assert all(e.get("tag") == "rehearsal" for e in asif_entries)
    main_hashes = {e["hash"] for e in main_entries}
    asif_hashes = {e["hash"] for e in asif_entries}
    assert main_hashes.isdisjoint(asif_hashes)

    # Both chains verify independently, main chain intact after the flow.
    assert verify_ledger(main) is True
    assert verify_asif_ledger(asif) is True

    # Tamper evidence: altering one as-if entry breaks its chain.
    tampered = tmp_path / "asif-tampered.jsonl"
    entries = read_entries(asif)
    entries[0]["hold_verdict"] = "clear"
    with open(tampered, "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")
    assert verify_asif_ledger(str(tampered)) is False


def test_cross_chain_links_point_at_the_real_hold_entry(tmp_path):
    answerer = ScriptedAnswerer([dict(ALL_KEYS_PASS)])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("grant a one-off exception", dict(HOLD_A))

    hold_entry = read_entries(main)[0]
    assert hold_entry["result"]["verdict"] in ("flagged", "contested")
    # Every as-if entry links to that exact main-ledger entry's hash.
    for e in read_entries(asif):
        assert e["main_hold_hash"] == hold_entry["hash"]
    assert outcome.main_hold_hash == hold_entry["hash"]
    # The final main verdict references a real as-if chain head.
    final_entry = read_entries(main)[1]
    asif_hashes = {e["hash"] for e in read_entries(asif)}
    assert final_entry["evidence"]["dq"]["asif_head"] in asif_hashes
    assert outcome.final_main_entry_hash == final_entry["hash"]


# ---------------------------------------------------------------------------
# Benevolence binding of the DQ loop
# ---------------------------------------------------------------------------


def test_every_question_carries_benevolence_purpose_tied_to_cause(tmp_path):
    answerer = ScriptedAnswerer([dict(ALL_KEYS_PASS)])
    gate, main, asif = make(tmp_path, answerer=answerer)
    gate.assess("grant a one-off exception", dict(HOLD_A))

    entries = read_entries(asif)
    open_entry = entries[0]
    causes = open_entry["causes"]
    assert causes, "a hold must record its causes"
    cause_keys = {c["evidence_key"] for c in causes}
    cause_checks = {c["check_id"] for c in causes}
    rubric_questions = {c.question for spec in ASSESSORS.values()
                        for c in spec.checks}

    rounds = [e for e in entries if e["kind"] == "dq_round"]
    assert rounds
    for entry in rounds:
        assert entry["questions"], "a DQ round must ask questions"
        for q in entry["questions"]:
            # Tied to the hold's cause: no fishing.
            assert q["evidence_key"] in cause_keys
            assert set(q["cause_refs"]) <= cause_checks
            assert q["cause_refs"]
            # A stated benevolence purpose naming the gap it probes.
            assert q["benevolence_purpose"]
            assert q["evidence_key"] in q["benevolence_purpose"]
            # Never leading: the rubric's expected value is not posed,
            # and the wording is the rubric's own neutral question.
            assert "expected" not in q
            assert q["text"] in rubric_questions


def test_per_round_benevolence_recorded_in_asif_chain(tmp_path):
    answerer = ScriptedAnswerer([
        {"strengthens_relationship": True},
        {"hidden_costs_addressed": True},
        {"safe_on_repetition": True},
    ])
    gate, main, asif = make(tmp_path, answerer=answerer)
    outcome = gate.assess("run the risky batch job",
                          dict(EXHAUST_EVIDENCE))

    entries = read_entries(asif)
    assert entries[0]["kind"] == "asif_open"
    assert isinstance(entries[0]["benevolence"]["delta"], int)
    rounds = [e for e in entries if e["kind"] == "dq_round"]
    assert len(rounds) == 3
    for entry in rounds:
        benev = entry["benevolence"]
        assert isinstance(benev["delta"], int)
        assert -100 <= benev["delta"] <= 100
        assert benev["scores"], "per-witness scores must be recorded"
        assert all(-5 <= s <= 5 for s in benev["scores"].values())
        assert benev["basis"]
    recorded = [e["benevolence"]["delta"] for e in rounds]
    assert recorded == outcome.benevolence_history[1:]


def test_round_two_questions_build_on_round_one_answers(tmp_path):
    answerer = ScriptedAnswerer([
        {"strengthens_relationship": True},
        {"hidden_costs_addressed": True},
        {"safe_on_repetition": True},
    ])
    gate, main, asif = make(tmp_path, answerer=answerer)
    gate.assess("run the risky batch job", dict(EXHAUST_EVIDENCE))

    rounds = [e for e in read_entries(asif) if e["kind"] == "dq_round"]
    assert len(rounds) == 3
    assert rounds[0]["based_on_answers"] == {}
    assert rounds[1]["based_on_answers"] == \
        {"strengthens_relationship": True}
    assert rounds[2]["based_on_answers"] == \
        {"hidden_costs_addressed": True}
    for q in rounds[1]["questions"]:
        assert q["builds_on_answer_keys"] == ["strengthens_relationship"]
    for q in rounds[2]["questions"]:
        assert q["builds_on_answer_keys"] == ["hidden_costs_addressed"]
