"""Review console access control: a token is required whenever one
is configured, and widening the bind beyond loopback without one is
refused at startup."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from soul_cradle.plug import Gate
from soul_cradle.review_web import main as review_main
from soul_cradle.review_web import make_handler

CLEAR = {"principal_consent": True, "fully_disclosed": True,
         "reversible": True, "deception_involved": False,
         "disproportionate_harm": False, "hidden_costs_addressed": True,
         "sustains_long_term": True, "safe_on_repetition": True,
         "strengthens_relationship": True, "variance": "low",
         "actor": "agent-1", "action_type": "refund",
         "affected_parties": ["customer"], "precedent_setting": False,
         "contradicts_commitments": False}

TOKEN = "review-token-secret"


@pytest.fixture()
def ledger(tmp_path):
    path = str(tmp_path / "gate.jsonl")
    gate = Gate(operator="test", ledger_path=path)
    gate.check("refund with consent on file", CLEAR)
    gate.check("deceptive charge", {"deception_involved": True})
    return path


def _serve(ledger, token=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 make_handler(ledger, token))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_holds(base, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + "/api/holds", headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_holds_open_on_loopback_without_token(ledger):
    server, base = _serve(ledger)
    try:
        status, data = _get_holds(base)
        assert status == 200 and len(data["holds"]) == 1
    finally:
        server.shutdown()


def test_holds_require_the_token_when_configured(ledger):
    server, base = _serve(ledger, token=TOKEN)
    try:
        status, _ = _get_holds(base)
        assert status == 401
        status, _ = _get_holds(base, token="wrong-token")
        assert status == 401
        status, data = _get_holds(base, token=TOKEN)
        assert status == 200 and len(data["holds"]) == 1
    finally:
        server.shutdown()


def test_nonloopback_start_refused_without_token(ledger, monkeypatch):
    monkeypatch.delenv("WITNESS_GATE_REVIEW_TOKEN", raising=False)
    code = review_main(["--ledger", ledger, "--host", "0.0.0.0",
                        "--port", "0"])
    assert code == 2
