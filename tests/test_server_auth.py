"""Server authentication, TLS, and record-file permissions.

Covers the CC6 controls on the HTTP gate server: bearer token
from the environment, fail-closed startup, the explicit
--allow-unauthenticated escape hatch, HTTPS via --cert/--key, and
0600 permissions on the ledger and standing audit files the
package creates.
"""
import http.client
import json
import os
import shutil
import ssl
import stat
import subprocess
import threading

import pytest

from soul_cradle import gate_server
from soul_cradle.gate_server import main as gate_main
from soul_cradle.gate_server import serve
from soul_cradle.plug import Gate, verify_ledger
from soul_cradle.standing import StandingAuthority

TOKEN = "test-token-123"
GOOD = {"principal_consent": True, "fully_disclosed": True,
        "reversible": True, "deception_involved": False,
        "affected_parties": ["customer"], "disproportionate_harm": False,
        "contradicts_commitments": False, "sustains_long_term": True,
        "hidden_costs_addressed": True, "safe_on_repetition": True,
        "strengthens_relationship": True, "precedent_setting": False,
        "variance": "low", "actor": "agent-7", "action_type": "refund"}


def run_server(**kwargs):
    srv = serve("127.0.0.1", 0, Gate(operator="test"), **kwargs)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv


def call(port, method, path, body=None, token=None, https=False):
    conn_cls = http.client.HTTPSConnection if https else \
        http.client.HTTPConnection
    kwargs = {"timeout": 5}
    if https:
        kwargs["context"] = ssl._create_unverified_context()
    conn = conn_cls("127.0.0.1", port, **kwargs)
    headers = {}
    payload = None
    if body is not None:
        payload = json.dumps(body)
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    conn.request(method, path, payload, headers)
    resp = conn.getresponse()
    data = json.loads(resp.read().decode())
    conn.close()
    return resp.status, data


@pytest.fixture()
def auth_server():
    srv = run_server(token=TOKEN)
    yield srv.server_address[1]
    srv.shutdown()


def test_missing_token_is_401(auth_server):
    status, data = call(auth_server, "GET", "/health")
    assert status == 401 and data["error"] == "unauthorized"
    status, data = call(auth_server, "POST", "/assess",
                        {"action": "refund", "evidence": GOOD})
    assert status == 401 and data["error"] == "unauthorized"


def test_wrong_token_is_401(auth_server):
    status, data = call(auth_server, "POST", "/assess",
                        {"action": "refund", "evidence": GOOD},
                        token="not-the-token")
    assert status == 401 and data["error"] == "unauthorized"


def test_right_token_succeeds(auth_server):
    status, data = call(auth_server, "GET", "/health", token=TOKEN)
    assert status == 200 and data["ok"] is True
    status, data = call(auth_server, "POST", "/assess",
                        {"action": "refund", "evidence": GOOD},
                        token=TOKEN)
    assert status == 200 and data["verdict"] == "clear"


def test_unauthenticated_request_never_reaches_the_gate(tmp_path):
    ledger = str(tmp_path / "ledger.jsonl")
    srv = serve("127.0.0.1", 0,
                Gate(operator="test", ledger_path=ledger), token=TOKEN)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        status, _ = call(srv.server_address[1], "POST", "/assess",
                         {"action": "refund", "evidence": GOOD})
        assert status == 401
    finally:
        srv.shutdown()
    # Nothing was judged, so nothing was sealed.
    assert not os.path.exists(ledger)


def test_startup_refused_without_token_or_flag(monkeypatch):
    monkeypatch.delenv(gate_server.TOKEN_ENV, raising=False)
    with pytest.raises(SystemExit):
        gate_server._resolve_token(False)
    called = []
    monkeypatch.setattr(gate_server, "serve",
                        lambda *a, **k: called.append((a, k)))
    with pytest.raises(SystemExit):
        gate_main(["--port", "0"])
    assert called == []


def test_startup_allowed_with_flag_and_warns(monkeypatch, capsys):
    monkeypatch.delenv(gate_server.TOKEN_ENV, raising=False)
    assert gate_server._resolve_token(True) is None
    assert "authentication is OFF" in capsys.readouterr().err

    captured = {}

    class FakeServer:
        def serve_forever(self):
            pass

    def fake_serve(host, port, gate, token=None, ssl_context=None):
        captured["token"] = token
        return FakeServer()

    monkeypatch.setattr(gate_server, "serve", fake_serve)
    gate_main(["--allow-unauthenticated", "--port", "0"])
    assert captured["token"] is None
    assert "auth: OFF" in capsys.readouterr().out


def test_startup_with_token_in_environment(monkeypatch, capsys):
    monkeypatch.setenv(gate_server.TOKEN_ENV, TOKEN)
    assert gate_server._resolve_token(False) == TOKEN

    captured = {}

    class FakeServer:
        def serve_forever(self):
            pass

    def fake_serve(host, port, gate, token=None, ssl_context=None):
        captured["token"] = token
        return FakeServer()

    monkeypatch.setattr(gate_server, "serve", fake_serve)
    gate_main(["--port", "0"])
    assert captured["token"] == TOKEN
    assert "auth: on" in capsys.readouterr().out


def _make_cert(tmp_path):
    cert = str(tmp_path / "cert.pem")
    key = str(tmp_path / "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048",
         "-keyout", key, "-out", cert, "-days", "1", "-nodes",
         "-subj", "/CN=localhost"],
        check=True, capture_output=True)
    return cert, key


@pytest.mark.skipif(not shutil.which("openssl"),
                    reason="openssl CLI not available")
def test_tls_context_builds_from_self_signed_cert(tmp_path):
    cert, key = _make_cert(tmp_path)
    context = gate_server._build_ssl_context(cert, key)
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


@pytest.mark.skipif(not shutil.which("openssl"),
                    reason="openssl CLI not available")
def test_https_round_trip_still_requires_token(tmp_path):
    cert, key = _make_cert(tmp_path)
    context = gate_server._build_ssl_context(cert, key)
    srv = run_server(token=TOKEN, ssl_context=context)
    try:
        port = srv.server_address[1]
        status, _ = call(port, "GET", "/health", https=True)
        assert status == 401
        status, data = call(port, "GET", "/health", token=TOKEN,
                            https=True)
        assert status == 200 and data["ok"] is True
    finally:
        srv.shutdown()


def test_half_tls_configuration_refused(monkeypatch):
    monkeypatch.setenv(gate_server.TOKEN_ENV, TOKEN)
    with pytest.raises(SystemExit):
        gate_main(["--cert", "cert.pem", "--port", "0"])
    with pytest.raises(SystemExit):
        gate_main(["--key", "key.pem", "--port", "0"])


def test_unloadable_certificate_refused(tmp_path, monkeypatch):
    monkeypatch.setenv(gate_server.TOKEN_ENV, TOKEN)
    bad = tmp_path / "bad.pem"
    bad.write_text("not a certificate")
    with pytest.raises(SystemExit):
        gate_main(["--cert", str(bad), "--key", str(bad),
                   "--port", "0"])


posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="POSIX file modes only")


@posix_only
def test_new_ledger_file_is_0600(tmp_path):
    ledger = str(tmp_path / "ledger.jsonl")
    gate = Gate(operator="test", ledger_path=ledger)
    gate.check("refund", GOOD)
    assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o600
    assert verify_ledger(ledger) is True


@posix_only
def test_wide_ledger_is_tightened_on_append(tmp_path):
    ledger = str(tmp_path / "ledger.jsonl")
    with open(ledger, "w", encoding="utf-8") as fh:
        fh.write("")
    os.chmod(ledger, 0o644)
    gate = Gate(operator="test", ledger_path=ledger)
    gate.check("refund", GOOD)
    assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o600
    assert verify_ledger(ledger) is True


@posix_only
def test_standing_audit_file_is_0600(tmp_path, monkeypatch):
    audit = str(tmp_path / "standing_audit.jsonl")
    monkeypatch.setenv("STANDING_AUDIT", audit)
    authority = StandingAuthority(key=b"k" * 32)
    # The permissions behavior lives in the audit write itself.
    authority._audit("test_event", "actor", "declaration", "detail")
    assert stat.S_IMODE(os.stat(audit).st_mode) == 0o600
