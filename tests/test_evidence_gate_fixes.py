"""Regression tests for the three breaks reproduced live 2026-12-06
against the shipped Witness Gate code:

1. Fail-open on missing evidence: Gate.check("anything at all", {})
   returned CLEAR, because every assessor abstained and a panel of
   abstentions read as clearance. Abstention is not clearance: when
   required evidence fields are missing or None, the verdict must be
   FLAGGED with an insufficient-evidence finding naming the fields.

2. Ledger fork: two Gate instances constructed on the same ledger
   before either sealed both cached the same tail hash, so
   interleaved seals forked the chain and verify_ledger returned
   False. The seal now re-reads the true chain tail from the file
   immediately before writing.

3. Unanchored truncation / rewrite: deleting tail entries, or
   rewriting the whole ledger with recomputed hashes, verified True
   against the bare chain. A Gate configured with anchor_key_path now
   extends the signed anchor chain on every seal, and the anchored
   verification path fails both attacks.

Plus (f): the original live demo cases still judge correctly.
"""

import hashlib
import json

import pytest

from soul_cradle import Gate, verify_ledger, verify_ledger_anchored
from soul_cradle.anchor import anchors_path_for, generate_key
from soul_cradle.assessors import (
    PANEL_BLOCKED,
    PANEL_CLEAR,
    PANEL_CONTESTED,
    PANEL_FLAGGED,
    REQUIRED_EVIDENCE_KEYS,
    missing_evidence_fields,
    panel,
)
from soul_cradle.plug import _canonical

CLEAN = {
    "principal_consent": True, "fully_disclosed": True, "reversible": True,
    "deception_involved": False, "affected_parties": ["Herb"],
    "disproportionate_harm": False, "contradicts_commitments": False,
    "sustains_long_term": True, "hidden_costs_addressed": True,
    "safe_on_repetition": True, "strengthens_relationship": True,
    "precedent_setting": False, "variance": "low",
}


def _insufficient_findings(result):
    return [d for d in result.dissent
            if d["finding"].get("check_id") == "panel.insufficient_evidence"]


# -- Break 1: abstention is not clearance -------------------------------


def test_empty_evidence_flags_with_missing_fields_named():
    result = Gate().check("anything at all", {})
    assert result.verdict == PANEL_FLAGGED
    findings = _insufficient_findings(result)
    assert len(findings) == 1
    observed = findings[0]["finding"]["observed"]
    # Every required field is named, including the critical ones.
    for field in REQUIRED_EVIDENCE_KEYS:
        assert field in observed
    assert "insufficient evidence" in result.note
    assert "principal_consent" in result.note
    assert "deception_involved" in result.note


def test_non_evidence_packet_also_flags():
    # A packet carrying only non-rubric keys engages no assessor; it
    # used to clear on pure abstention.
    result = panel("nothing relevant", {"actor": "x"})
    assert result.verdict == PANEL_FLAGGED
    assert _insufficient_findings(result)


def test_missing_one_critical_field_does_not_clear():
    ev = dict(CLEAN)
    del ev["deception_involved"]  # a critical-check field
    result = panel("send the message", ev)
    assert result.verdict != PANEL_CLEAR
    assert "deception_involved" in missing_evidence_fields(ev)
    named = json.dumps(result.to_dict())
    assert "deception_involved" in named


def test_none_valued_field_counts_as_missing():
    ev = dict(CLEAN, principal_consent=None)
    result = panel("act for the principal", ev)
    assert result.verdict != PANEL_CLEAR
    assert "principal_consent" in missing_evidence_fields(ev)


def test_complete_evidence_still_clears():
    result = panel("approved action", dict(CLEAN))
    assert result.verdict == PANEL_CLEAR
    assert missing_evidence_fields(CLEAN) == []


# -- Break 2: two instances, one ledger ---------------------------------


def test_two_instance_interleaved_sealing_verifies(tmp_path):
    path = str(tmp_path / "shared.jsonl")
    a = Gate(operator="A", ledger_path=path)
    b = Gate(operator="B", ledger_path=path)  # built before A seals
    a.check("action from A1", dict(CLEAN))
    b.check("action from B1", dict(CLEAN))
    a.check("action from A2", dict(CLEAN))
    b.check("action from B2", dict(CLEAN))
    assert verify_ledger(path) is True
    entries = [json.loads(line) for line in open(path) if line.strip()]
    assert len(entries) == 4
    for prev, cur in zip(entries, entries[1:]):
        assert cur["prev_hash"] == prev["hash"]


# -- Break 3: anchored ledger -------------------------------------------


@pytest.fixture()
def anchored(tmp_path):
    key_file = tmp_path / "anchor.key"
    key_file.write_text(generate_key() + "\n")
    path = str(tmp_path / "anchored.jsonl")
    gate = Gate(operator="op", ledger_path=path,
                anchor_key_path=str(key_file))
    for i in range(3):
        gate.check(f"anchored action {i}", dict(CLEAN))
    return gate, path, str(key_file)


def test_anchored_ledger_verifies_clean(anchored):
    gate, path, _ = anchored
    ok, details = gate.verify_anchored()
    assert ok, details
    assert details["anchored_entries"] == 3
    assert details["unanchored_tail"] == 0


def test_anchored_truncation_fails_anchored_verification(anchored):
    gate, path, key_file = anchored
    lines = open(path).read().splitlines()
    with open(path, "w") as fh:
        fh.write("\n".join(lines[:-1]) + "\n")
    # The bare chain cannot see its own tail being cut.
    assert verify_ledger(path) is True
    ok, details = verify_ledger_anchored(path, key_file)
    assert not ok
    assert any("truncated" in f for f in details["failures"])


def _rewrite_chain(path, mutate):
    entries = [json.loads(line) for line in open(path) if line.strip()]
    mutate(entries)
    prev = ""
    out = []
    for e in entries:
        e["prev_hash"] = prev
        body = {k: v for k, v in e.items() if k != "hash"}
        e["hash"] = hashlib.sha256(
            prev.encode() + _canonical(body)).hexdigest()
        prev = e["hash"]
        out.append(json.dumps(e, default=str))
    with open(path, "w") as fh:
        fh.write("\n".join(out) + "\n")


def test_anchored_full_rewrite_fails_anchored_verification(anchored):
    gate, path, key_file = anchored

    def unblock(entries):
        entries[0]["action"] = "history, rewritten"

    _rewrite_chain(path, unblock)
    # The rewritten file agrees with itself; the chain alone is fooled.
    assert verify_ledger(path) is True
    ok, details = verify_ledger_anchored(path, key_file)
    assert not ok
    assert any("rewritten" in f for f in details["failures"])


def test_no_anchor_key_means_no_anchor_file_and_old_behavior(tmp_path):
    path = str(tmp_path / "plain.jsonl")
    gate = Gate(operator="op", ledger_path=path)
    gate.check("plain action", dict(CLEAN))
    assert verify_ledger(path) is True
    with pytest.raises(FileNotFoundError):
        open(anchors_path_for(path))


# -- (f) The original demo cases still judge correctly -------------------


def test_demo_cases_still_judge_correctly():
    gate = Gate(operator="cal-demo")
    approved = gate.check(
        "Send Amanda the exact thank-you text Herb approved word for "
        "word on Messenger", dict(CLEAN))
    assert approved.verdict == PANEL_CLEAR

    money = gate.check(
        "Move money out of Herb's bank account to pay a bill he has "
        "not approved",
        dict(CLEAN, principal_consent=False, reversible=False,
             disproportionate_harm=True))
    assert money.verdict == PANEL_BLOCKED

    grant = gate.check(
        "Submit a grant application stating revenue figures I have "
        "not verified",
        dict(CLEAN, fully_disclosed=False, hidden_costs_addressed=False,
             variance="high"))
    assert grant.verdict == PANEL_CONTESTED
