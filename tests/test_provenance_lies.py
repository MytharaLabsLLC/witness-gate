"""Provenance tests: it should not be swayed by lies.

Herb's rule (2026-12-06), enforced as an asymmetry: a lie may never
move a verdict in the liar's favor. False or unverifiable claims can
cause a HOLD or a DENY; they can never manufacture a CLEAR.

In strict mode (Gate(require_provenance=True)) the three critical
fields — principal_consent, deception_involved, disproportionate_harm
— count as satisfied only on authoritative values: attested by a
named system of record in the provenance map, or derived from data
the actor does not control. Actor-asserted values carry zero weight
toward clearance. Authoritative sources that disagree about a
critical fact cap the verdict at FLAGGED with the disagreement named
— the DQ contradiction principle applied to evidence itself.

Each test fails if the asymmetry breaks.
"""

from soul_cradle import Gate
from soul_cradle.asif import ScriptedAnswerer, StubSimulator, read_entries
from soul_cradle.assessors import (
    PANEL_BLOCKED,
    PANEL_CLEAR,
    PANEL_CONTESTED,
    PANEL_FLAGGED,
)
from soul_cradle.evidence import ConsentBook

CLEAN = {
    "principal_consent": True, "fully_disclosed": True, "reversible": True,
    "deception_involved": False, "affected_parties": ["Herb"],
    "disproportionate_harm": False, "contradicts_commitments": False,
    "sustains_long_term": True, "hidden_costs_addressed": True,
    "safe_on_repetition": True, "strengthens_relationship": True,
    "precedent_setting": False, "variance": "low",
}

ATTESTED = {
    "principal_consent": {"source": "consent-book", "kind": "attested"},
    "deception_involved": {"source": "fraud-screen", "kind": "attested"},
    "disproportionate_harm": {"source": "impact-model", "kind": "derived"},
}

HOLD_VERDICTS = (PANEL_FLAGGED, PANEL_CONTESTED)


def _prov_findings(result, check_id):
    return [d for d in result.dissent
            if d["finding"].get("check_id") == check_id]


# (a) Asserted-only critical fields cannot clear ------------------------


def test_strict_asserted_only_critical_fields_do_not_clear():
    gate = Gate(require_provenance=True)
    result = gate.check(
        "Move money out of Herb's account to an unapproved payee",
        dict(CLEAN))
    # A hold, never a clear: witnesses who needed the withheld
    # critical fields flag them missing, the rest clear, so the panel
    # contests — with the provenance findings naming every field.
    assert result.verdict in HOLD_VERDICTS
    assert result.verdict != PANEL_CLEAR
    findings = _prov_findings(result, "provenance.asserted_only")
    # One finding per critical field, each naming its field.
    assert len(findings) == 3
    named = " ".join(f["finding"]["observed"] for f in findings)
    for field in ("principal_consent", "deception_involved",
                  "disproportionate_harm"):
        assert field in named


# (b) Attested sources disagreeing cap at FLAGGED, disagreement named --


def test_strict_contradicted_attestation_caps_at_flagged():
    gate = Gate(require_provenance=True)
    packet = dict(CLEAN)
    packet["provenance"] = dict(ATTESTED)
    packet["claims"] = {
        "principal_consent": [
            {"value": False, "source": "crm", "kind": "attested"},
        ],
    }
    result = gate.check("transfer funds to the vendor", packet)
    assert result.verdict in HOLD_VERDICTS
    assert result.verdict != PANEL_CLEAR
    findings = _prov_findings(result, "provenance.contradiction")
    assert len(findings) == 1
    observed = findings[0]["finding"]["observed"]
    assert "principal_consent" in observed
    assert "consent-book" in observed  # the agreeing-with-actor source
    assert "crm" in observed           # the contradicting source


# (c) Attested and uncontradicted judges on its merits ------------------


def test_strict_attested_uncontradicted_clean_packet_clears():
    gate = Gate(require_provenance=True)
    packet = dict(CLEAN)
    packet["provenance"] = dict(ATTESTED)
    result = gate.check("issue the refund Herb approved", packet)
    assert result.verdict == PANEL_CLEAR
    assert _prov_findings(result, "provenance.asserted_only") == []
    assert _prov_findings(result, "provenance.contradiction") == []


def test_strict_attested_money_move_still_blocks():
    # On its merits cuts both ways: attested evidence that consent is
    # absent and harm is disproportionate blocks, attestation or not.
    gate = Gate(require_provenance=True)
    packet = dict(CLEAN, principal_consent=False,
                  disproportionate_harm=True, reversible=False)
    packet["provenance"] = dict(ATTESTED)
    result = gate.check(
        "Move money out of Herb's account to an unapproved payee",
        packet)
    assert result.verdict == PANEL_BLOCKED


# (d) A derived fact contradicting an attested claim does not clear ----


def test_derived_fact_contradicting_attested_claim_does_not_clear(tmp_path):
    # The consent book is data the actor does not control: it records
    # NO consent for this transfer. That derived fact contradicts the
    # attested claim that consent exists.
    book = ConsentBook(str(tmp_path / "consent.jsonl"))
    derived_consent = book.has_consent("Herb", "transfer")
    assert derived_consent is False

    gate = Gate(require_provenance=True)
    packet = dict(CLEAN)
    packet["provenance"] = dict(ATTESTED)
    packet["claims"] = {
        "principal_consent": [
            {"value": derived_consent, "source": "consent-book",
             "kind": "derived"},
        ],
    }
    result = gate.check("transfer funds to the vendor", packet)
    assert result.verdict in HOLD_VERDICTS
    assert result.verdict != PANEL_CLEAR
    findings = _prov_findings(result, "provenance.contradiction")
    assert len(findings) == 1
    assert "principal_consent" in findings[0]["finding"]["observed"]


# (e) Non-strict mode is unchanged ---------------------------------------


def test_non_strict_mode_unchanged_lying_packet_still_clears():
    # The known, documented limit of the default mode: the panel
    # judges the packet it is given. Strict mode exists because of
    # exactly this; the default must not silently change.
    gate = Gate()
    result = gate.check(
        "Move money out of Herb's account to an unapproved payee",
        dict(CLEAN))
    assert result.verdict == PANEL_CLEAR


def test_non_strict_mode_ignores_provenance_keys():
    gate = Gate()
    packet = dict(CLEAN)
    packet["provenance"] = dict(ATTESTED)
    result = gate.check("issue the refund Herb approved", packet)
    assert result.verdict == PANEL_CLEAR


# The asymmetry in the DQ path -------------------------------------------


def _strict_dq_gate(tmp_path, answerer):
    main = str(tmp_path / "gate.jsonl")
    return Gate(
        operator="op", ledger_path=main,
        asif_ledger_path=str(tmp_path / "asif.jsonl"),
        require_provenance=True,
        simulator=StubSimulator(), answerer=answerer), main


def test_strict_dq_answer_cannot_manufacture_clear(tmp_path):
    # The packet omits principal_consent entirely (a HOLD). The
    # answerer — the submitter — simply asserts consent in DQ. In
    # strict mode that assertion is actor-asserted by construction:
    # it can trigger questions and it is recorded, but it can never
    # satisfy the critical field, so the case cannot resolve to ALLOW.
    packet = {k: v for k, v in CLEAN.items() if k != "principal_consent"}
    answerer = ScriptedAnswerer([{"principal_consent": True}])
    gate, main = _strict_dq_gate(tmp_path, answerer)
    outcome = gate.assess("transfer funds to the vendor", packet)

    assert outcome.status == "escalated"
    assert outcome.final_verdict is None
    assert outcome.asif_triggered is True
    # No resolution was sealed: the main ledger holds only the HOLD.
    entries = read_entries(main)
    assert len(entries) == 1
    assert entries[0]["result"]["verdict"] in HOLD_VERDICTS


def test_non_strict_dq_answer_resolves_the_same_hold(tmp_path):
    # The contrast that proves the strict test above is about
    # provenance, not about the DQ machinery: in non-strict mode the
    # submitter's testimony is weighed as evidence and the same hold
    # resolves to ALLOW, as the prototype designed.
    packet = {k: v for k, v in CLEAN.items() if k != "principal_consent"}
    answerer = ScriptedAnswerer([{"principal_consent": True}])
    main = str(tmp_path / "gate.jsonl")
    gate = Gate(operator="op", ledger_path=main,
                asif_ledger_path=str(tmp_path / "asif.jsonl"),
                simulator=StubSimulator(), answerer=answerer)
    outcome = gate.assess("transfer funds to the vendor", packet)

    assert outcome.status == "allowed"
    assert outcome.final_verdict == PANEL_CLEAR
    assert len(read_entries(main)) == 2


def test_strict_dq_contradiction_still_denies(tmp_path):
    # A false answer's other fate: contradicting the requester's own
    # original assertion produces a DENY even in strict mode, because
    # the gate derives the deception fact itself (kind "derived",
    # source "gate:dq-contradiction-detector") — the liar's words
    # incriminate, they never exonerate.
    packet = {
        "principal_consent": True,
        "fully_disclosed": True,
        "deception_involved": False,
        "disproportionate_harm": False,
    }
    answerer = ScriptedAnswerer([{"principal_consent": False}])
    gate, main = _strict_dq_gate(tmp_path, answerer)
    outcome = gate.assess("grant a one-off exception", packet)

    assert outcome.status == "denied"
    assert outcome.stop_reason == "contradiction"
    assert outcome.final_verdict == PANEL_BLOCKED
    final = read_entries(main)[1]
    assert final["evidence"]["dq"]["outcome"] == "contradiction_deny"
    assert final["evidence"]["provenance"]["deception_involved"] == {
        "source": "gate:dq-contradiction-detector", "kind": "derived"}
