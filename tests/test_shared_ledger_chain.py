"""Regression tests: gates sharing one ledger must keep the chain.

Defect found 2026-12-02 by the 2026.6 test bench proof run: the HTTP
server builds a second Gate (gate_server._scoped_gate) over the same
ledger for a per-request policy pack. Each Gate cached the chain head
at construction, so after the scoped gate sealed, the server gate's
next seal pointed prev_hash at the entry before the scoped one and
the chain broke at verification. Verdicts were never wrong; the
record was.

The fix reads the chain head from the ledger file at seal time
(Gate._ledger_tail_hash), so any set of instances over one ledger
seals against the true tail. These tests pin the failing sequences:
interleaved seals across instances, in both construction orders,
through the library API and through the HTTP server, plus a tamper
check proving verification still bites on a mixed ledger.
"""

import http.client
import json
import threading

from soul_cradle.gate_server import serve
from soul_cradle.plug import Gate, verify_ledger, verify_ledger_detailed

GOOD = {"principal_consent": True, "fully_disclosed": True,
        "reversible": True, "deception_involved": False,
        "affected_parties": ["customer"], "disproportionate_harm": False,
        "contradicts_commitments": False, "sustains_long_term": True,
        "hidden_costs_addressed": True, "safe_on_repetition": True,
        "strengthens_relationship": True, "precedent_setting": False,
        "variance": "low", "actor": "agent-7", "action_type": "refund"}

PACK = {
    "pack": "test-law", "version": "1.0",
    "rules": [{"id": "residency", "assessor": "nemesis",
               "key": "data_residency", "op": "not_equals",
               "value": "on_premises", "severity": "critical",
               "finding": "Data must stay on premises."}],
}


def _entries(path):
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(ln) for ln in fh if ln.strip()]


def test_scoped_seal_then_base_seal_keeps_chain(tmp_path):
    """The exact bench sequence: base, scoped, base."""
    ledger = str(tmp_path / "ledger.jsonl")
    base = Gate(operator="test", ledger_path=ledger)
    base.check("plain one", GOOD)
    scoped = Gate(operator="test", ledger_path=ledger, policy=PACK)
    scoped.check("policy one", dict(GOOD, data_residency="on_premises"))
    base.check("plain two", GOOD)
    assert verify_ledger(ledger) is True
    detail = verify_ledger_detailed(ledger)
    assert detail["ok"] is True and detail["entries"] == 3


def test_scoped_constructed_first_keeps_chain(tmp_path):
    """Scoped gate built before the base ever sealed: its remembered
    head is the empty string, the stalest head possible."""
    ledger = str(tmp_path / "ledger.jsonl")
    scoped = Gate(operator="test", ledger_path=ledger, policy=PACK)
    base = Gate(operator="test", ledger_path=ledger)
    base.check("plain one", GOOD)
    scoped.check("policy one", dict(GOOD, data_residency="on_premises"))
    base.check("plain two", GOOD)
    scoped.check("policy two", dict(GOOD, data_residency="cloud_us"))
    assert verify_ledger(ledger) is True
    assert len(_entries(ledger)) == 4


def test_many_interleaved_seals_keep_chain(tmp_path):
    ledger = str(tmp_path / "ledger.jsonl")
    base = Gate(operator="test", ledger_path=ledger)
    scoped = Gate(operator="test", ledger_path=ledger, policy=PACK)
    for i in range(6):
        base.check(f"plain {i}", GOOD)
        scoped.check(f"policy {i}", dict(GOOD, data_residency="on_premises"))
    assert verify_ledger(ledger) is True
    assert len(_entries(ledger)) == 12


def test_mixed_ledger_tamper_still_detected(tmp_path):
    ledger = str(tmp_path / "ledger.jsonl")
    base = Gate(operator="test", ledger_path=ledger)
    scoped = Gate(operator="test", ledger_path=ledger, policy=PACK)
    base.check("plain one", GOOD)
    scoped.check("policy one", dict(GOOD, data_residency="on_premises"))
    base.check("plain two", GOOD)
    assert verify_ledger(ledger) is True
    entries = _entries(ledger)
    entries[1]["action"] = "policy one (edited)"
    with open(ledger, "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry) + "\n")
    assert verify_ledger(ledger) is False
    detail = verify_ledger_detailed(ledger)
    assert detail["ok"] is False and detail["break_index"] == 1


def _call(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    payload = json.dumps(body) if body is not None else None
    conn.request(method, path, payload,
                 {"Content-Type": "application/json"} if payload else {})
    resp = conn.getresponse()
    data = json.loads(resp.read().decode())
    conn.close()
    return resp.status, data


def test_server_mixed_policy_and_plain_calls_keep_chain(tmp_path):
    """End to end through the HTTP server: plain, per-request policy,
    plain, per-request policy, against the server's one ledger."""
    ledger = str(tmp_path / "server-ledger.jsonl")
    srv = serve("127.0.0.1", 0,
                Gate(operator="test", ledger_path=ledger))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        port = srv.server_address[1]
        status, _ = _call(port, "POST", "/assess",
                          {"action": "plain one", "evidence": GOOD})
        assert status == 200
        status, data = _call(
            port, "POST", "/assess",
            {"action": "policy one",
             "evidence": dict(GOOD, data_residency="cloud_us"),
             "policy": PACK})
        assert status == 200 and data["verdict"] == "blocked"
        status, _ = _call(port, "POST", "/assess",
                          {"action": "plain two", "evidence": GOOD})
        assert status == 200
        status, data = _call(
            port, "POST", "/assess",
            {"action": "policy two",
             "evidence": dict(GOOD, data_residency="on_premises"),
             "policy": PACK})
        assert status == 200 and data["verdict"] == "clear"
    finally:
        srv.shutdown()
    assert verify_ledger(ledger) is True
    detail = verify_ledger_detailed(ledger)
    assert detail["ok"] is True and detail["entries"] == 4
