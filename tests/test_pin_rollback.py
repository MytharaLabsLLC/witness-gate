"""Rollback pin tests: the one break still standing after the fix cycle.

Anchors catch truncation and full rewrites, but rolling the ledger
AND its anchors back together to an earlier state leaves a pair that
agrees with itself. The cure is a high-water mark kept somewhere the
ledger's writer cannot reach: after every anchor, a Gate configured
with pin_path writes a pin record (latest anchor hash + anchored
entry count + timestamp) to that path, and anchored verification
fails when the pin remembers a later anchored state than the ledger
and anchors present.

The honest limit is tested too: the same rollback against a gate
with NO pin still passes anchored verification. A pin the attacker
can also rewrite is no cure; the pin belongs in a git commit, a
timestamp service, or another machine.
"""

import json
import shutil

import pytest

from soul_cradle import Gate, verify_ledger, verify_ledger_anchored
from soul_cradle.anchor import anchors_path_for, generate_key

CLEAN = {
    "principal_consent": True, "fully_disclosed": True, "reversible": True,
    "deception_involved": False, "affected_parties": ["Herb"],
    "disproportionate_harm": False, "contradicts_commitments": False,
    "sustains_long_term": True, "hidden_costs_addressed": True,
    "safe_on_repetition": True, "strengthens_relationship": True,
    "precedent_setting": False, "variance": "low",
}


def _build(tmp_path, with_pin, snapshot_at=2, total=4):
    """Seal `total` entries, snapshotting ledger+anchors at `snapshot_at`.

    Returns (gate, ledger, key, pin, snapshot_ledger, snapshot_anchors).
    The pin deliberately lives in a different directory than the ledger.
    """
    ledger = str(tmp_path / "gate.jsonl")
    key_path = tmp_path / "anchor.key"
    key_path.write_text(generate_key())
    pin = str(tmp_path / "elsewhere" / "gate.pin") if with_pin else None
    gate = Gate(operator="op", ledger_path=ledger,
                anchor_key_path=str(key_path), pin_path=pin)
    anchors = anchors_path_for(ledger)
    snap_ledger = str(tmp_path / "snap-ledger.jsonl")
    snap_anchors = str(tmp_path / "snap-anchors.jsonl")
    for i in range(total):
        gate.check(f"legit action {i}", dict(CLEAN))
        if i + 1 == snapshot_at:
            shutil.copy(ledger, snap_ledger)
            shutil.copy(anchors, snap_anchors)
    return gate, ledger, str(key_path), pin, snap_ledger, snap_anchors


def _roll_back(ledger, snap_ledger, snap_anchors):
    shutil.copy(snap_ledger, ledger)
    shutil.copy(snap_anchors, anchors_path_for(ledger))


def test_pin_written_outside_ledger_dir_and_tracks_latest_anchor(tmp_path):
    gate, ledger, key, pin, _, _ = _build(tmp_path, with_pin=True)
    pin_data = json.loads(open(pin).read())
    assert pin_data["entries"] == 4
    anchors = [json.loads(l) for l in open(anchors_path_for(ledger))]
    assert pin_data["anchor_hash"] == anchors[-1]["anchor_hash"]
    assert pin_data["head"] == anchors[-1]["head"]
    # The pin lives outside the ledger's own directory tree branch:
    # a sibling "elsewhere" directory, not next to the ledger.
    assert "/elsewhere/" in pin


def test_anchored_roundtrip_with_pin_verifies(tmp_path):
    gate, ledger, key, pin, _, _ = _build(tmp_path, with_pin=True)
    ok, details = gate.verify_anchored()
    assert ok is True
    assert details["pin"]["entries"] == 4
    ok2, _ = verify_ledger_anchored(ledger, key, pin)
    assert ok2 is True


def test_rollback_with_pin_fails_verification(tmp_path):
    gate, ledger, key, pin, snap_ledger, snap_anchors = _build(
        tmp_path, with_pin=True)
    _roll_back(ledger, snap_ledger, snap_anchors)

    # The bare chain still verifies — that is what makes rollback the
    # dangerous attack. The pin is what catches it.
    assert verify_ledger(ledger) is True
    ok, details = gate.verify_anchored()
    assert ok is False
    assert any("rollback" in f for f in details["failures"]), \
        details["failures"]
    ok2, details2 = verify_ledger_anchored(ledger, key, pin)
    assert ok2 is False
    assert any("rollback" in f for f in details2["failures"])


def test_rollback_without_pin_still_passes_honest_limit(tmp_path):
    # DOCUMENTED LIMIT, not a bug: with no pin, ledger+anchors rolled
    # back together verify clean. This test pins the limit down so
    # nobody mistakes the anchor alone for a rollback cure.
    gate, ledger, key, pin, snap_ledger, snap_anchors = _build(
        tmp_path, with_pin=False)
    assert pin is None
    _roll_back(ledger, snap_ledger, snap_anchors)
    ok, details = gate.verify_anchored()
    assert ok is True
    assert details["anchored_entries"] == 2


def test_pin_deleted_fails_verification(tmp_path):
    gate, ledger, key, pin, _, _ = _build(tmp_path, with_pin=True)
    import os
    os.remove(pin)
    ok, details = gate.verify_anchored()
    assert ok is False
    assert any("pin file missing" in f for f in details["failures"])


def test_pin_path_requires_anchor_key(tmp_path):
    with pytest.raises(ValueError):
        Gate(pin_path=str(tmp_path / "gate.pin"))
