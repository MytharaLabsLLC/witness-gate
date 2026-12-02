"""Named API identities: key files, scopes, revocation, expiry,
the admin CLI, and the HTTP access audit log.

Builds on the shared-token controls in test_server_auth.py. Here
the server authenticates against a key file of named, scoped,
revocable identities, the legacy token acts only as a bootstrap
when no key file is configured, and every request lands in an
access log that never carries token material.
"""
import http.client
import json
import os
import stat
import threading
from datetime import datetime, timedelta, timezone

import pytest

from soul_cradle import api_keys, gate_server
from soul_cradle.api_keys import (KeyAuthenticator, hash_token,
                                  load_api_keys)
from soul_cradle.gate_server import main as gate_main
from soul_cradle.gate_server import serve
from soul_cradle.plug import Gate

GOOD = {"principal_consent": True, "fully_disclosed": True,
        "reversible": True, "deception_involved": False,
        "affected_parties": ["customer"], "disproportionate_harm": False,
        "contradicts_commitments": False, "sustains_long_term": True,
        "hidden_costs_addressed": True, "safe_on_repetition": True,
        "strengthens_relationship": True, "precedent_setting": False,
        "variance": "low", "actor": "agent-7", "action_type": "refund"}

FULL_TOKEN = "full-token-secret"
READ_TOKEN = "read-token-secret"
REVOKED_TOKEN = "revoked-token-secret"
EXPIRED_TOKEN = "expired-token-secret"
LEGACY_TOKEN = "legacy-token-secret"


def _record(key_id, name, token, scopes, status="active",
            expires_at=None):
    return {"id": key_id, "name": name,
            "token_hash": hash_token(token), "scopes": scopes,
            "status": status, "created_at": "2026-11-30T00:00:00Z",
            "expires_at": expires_at}


def _past():
    moment = datetime.now(timezone.utc) - timedelta(days=1)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture()
def keys_file(tmp_path):
    path = str(tmp_path / "keys.json")
    records = [
        _record("full", "Full access service", FULL_TOKEN,
                ["read", "assess"]),
        _record("reader", "Read only monitor", READ_TOKEN, ["read"]),
        _record("gone", "Former integration", REVOKED_TOKEN,
                ["read", "assess"], status="revoked"),
        _record("stale", "Expired pilot", EXPIRED_TOKEN,
                ["read", "assess"], expires_at=_past()),
    ]
    api_keys.write_api_keys(path, records)
    return path


def run_server(**kwargs):
    srv = serve("127.0.0.1", 0, Gate(operator="test"), **kwargs)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv


def call(port, method, path, body=None, token=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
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
def named_server(keys_file):
    srv = run_server(
        authenticator=KeyAuthenticator.from_file(keys_file))
    yield srv.server_address[1]
    srv.shutdown()


def test_named_key_succeeds(named_server):
    status, data = call(named_server, "GET", "/health",
                        token=FULL_TOKEN)
    assert status == 200 and data["ok"] is True
    status, data = call(named_server, "POST", "/assess",
                        {"action": "refund", "evidence": GOOD},
                        token=FULL_TOKEN)
    assert status == 200 and data["verdict"] == "clear"
    status, data = call(named_server, "POST", "/check",
                        {"action": "refund", "evidence": GOOD},
                        token=FULL_TOKEN)
    assert status == 200 and data["verdict"] == "clear"


def test_unknown_token_is_401(named_server):
    status, data = call(named_server, "GET", "/health",
                        token="no-such-token")
    assert status == 401 and data["error"] == "unauthorized"
    status, _ = call(named_server, "POST", "/assess",
                     {"action": "refund", "evidence": GOOD})
    assert status == 401


def test_revoked_key_is_401(named_server):
    status, _ = call(named_server, "GET", "/health",
                     token=REVOKED_TOKEN)
    assert status == 401
    status, _ = call(named_server, "POST", "/assess",
                     {"action": "refund", "evidence": GOOD},
                     token=REVOKED_TOKEN)
    assert status == 401


def test_expired_key_is_401(named_server):
    status, _ = call(named_server, "GET", "/health",
                     token=EXPIRED_TOKEN)
    assert status == 401
    status, _ = call(named_server, "POST", "/assess",
                     {"action": "refund", "evidence": GOOD},
                     token=EXPIRED_TOKEN)
    assert status == 401


def test_insufficient_scope_is_403(named_server):
    status, data = call(named_server, "GET", "/health",
                        token=READ_TOKEN)
    assert status == 200
    status, data = call(named_server, "POST", "/assess",
                        {"action": "refund", "evidence": GOOD},
                        token=READ_TOKEN)
    assert status == 403 and data["error"] == "forbidden"


def test_key_file_is_authoritative_over_legacy_token(keys_file,
                                                     monkeypatch):
    # With a key file configured, the legacy environment token is
    # not an identity anymore, even at the CLI level.
    monkeypatch.setenv(gate_server.TOKEN_ENV, LEGACY_TOKEN)
    monkeypatch.delenv(api_keys.API_KEYS_ENV, raising=False)
    captured = {}

    class FakeServer:
        def serve_forever(self):
            pass

    def fake_serve(host, port, gate, **kwargs):
        captured.update(kwargs)
        return FakeServer()

    monkeypatch.setattr(gate_server, "serve", fake_serve)
    gate_main(["--api-keys-file", keys_file, "--port", "0"])
    assert isinstance(captured["authenticator"], KeyAuthenticator)
    assert captured["token"] is None


def test_legacy_token_fallback_via_serve(tmp_path):
    access = str(tmp_path / "access.jsonl")
    srv = run_server(token=LEGACY_TOKEN, access_log_path=access)
    try:
        port = srv.server_address[1]
        status, _ = call(port, "GET", "/health", token=LEGACY_TOKEN)
        assert status == 200
        status, data = call(port, "POST", "/assess",
                            {"action": "refund", "evidence": GOOD},
                            token=LEGACY_TOKEN)
        assert status == 200 and data["verdict"] == "clear"
    finally:
        srv.shutdown()
    entries = [json.loads(line)
               for line in open(access, encoding="utf-8")]
    assert entries and all(
        e["identity_id"] == "primary-service" for e in entries)


@pytest.mark.parametrize("content", [
    None,                       # missing file
    "{not json",                # malformed JSON
    '{"keys": []}',             # empty key list
    '{"keys": [{"id": "x"}]}',  # incomplete record
    '{"keys": [{"id": "x", "name": "X", "token_hash": "zz", '
    '"scopes": ["read"], "status": "active", '
    '"created_at": "2026-11-30T00:00:00Z", "expires_at": null}]}',
])
def test_key_file_problems_refuse_startup(tmp_path, monkeypatch,
                                          content):
    monkeypatch.delenv(gate_server.TOKEN_ENV, raising=False)
    monkeypatch.delenv(api_keys.API_KEYS_ENV, raising=False)
    path = str(tmp_path / "keys.json")
    if content is not None:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    with pytest.raises(api_keys.ApiKeysError):
        load_api_keys(path)
    called = []
    monkeypatch.setattr(gate_server, "serve",
                        lambda *a, **k: called.append((a, k)))
    with pytest.raises(SystemExit):
        gate_main(["--api-keys-file", path, "--port", "0"])
    assert called == []


def test_access_log_records_requests_without_secrets(keys_file,
                                                     tmp_path):
    access = str(tmp_path / "access.jsonl")
    marker = "unique-action-marker-4411"
    srv = run_server(
        authenticator=KeyAuthenticator.from_file(keys_file),
        access_log_path=access)
    try:
        port = srv.server_address[1]
        call(port, "GET", "/health", token=FULL_TOKEN)
        call(port, "POST", "/assess",
             {"action": marker, "evidence": GOOD}, token=FULL_TOKEN)
        call(port, "POST", "/assess",
             {"action": marker, "evidence": GOOD}, token=READ_TOKEN)
        call(port, "GET", "/health", token=REVOKED_TOKEN)
        call(port, "GET", "/health", token="mystery-token")
        call(port, "GET", "/health")
    finally:
        srv.shutdown()
    raw = open(access, encoding="utf-8").read()
    entries = [json.loads(line) for line in raw.splitlines()]
    assert [e["status"] for e in entries] == \
        [200, 200, 403, 401, 401, 401]
    assert entries[0]["identity_id"] == "full"
    assert entries[0]["identity_name"] == "Full access service"
    assert entries[0]["method"] == "GET"
    assert entries[0]["path"] == "/health"
    assert entries[0]["remote"] == "127.0.0.1"
    assert entries[1]["path"] == "/assess"
    # A refused request still names the key it carried, so revoked
    # and under-scoped attempts stay attributable.
    assert entries[2]["identity_id"] == "reader"
    assert entries[3]["identity_id"] == "gone"
    assert entries[4]["identity_id"] is None
    assert entries[5]["identity_id"] is None
    for secret in (FULL_TOKEN, READ_TOKEN, REVOKED_TOKEN,
                   "mystery-token", hash_token(FULL_TOKEN),
                   hash_token(READ_TOKEN), marker, "principal_consent"):
        assert secret not in raw


def test_access_log_failure_withholds_verdict(keys_file, tmp_path):
    access = str(tmp_path / "no-such-dir" / "access.jsonl")
    srv = run_server(
        authenticator=KeyAuthenticator.from_file(keys_file),
        access_log_path=access)
    try:
        port = srv.server_address[1]
        status, data = call(port, "POST", "/assess",
                            {"action": "refund", "evidence": GOOD},
                            token=FULL_TOKEN)
        assert status == 503
        assert "verdict" not in data
        # Reads do not release judgments, so they still answer.
        status, data = call(port, "GET", "/health", token=FULL_TOKEN)
        assert status == 200 and data["ok"] is True
    finally:
        srv.shutdown()


posix_only = pytest.mark.skipif(os.name != "posix",
                                reason="POSIX file modes only")


@posix_only
def test_key_and_access_files_are_0600(keys_file, tmp_path):
    assert stat.S_IMODE(os.stat(keys_file).st_mode) == 0o600
    access = str(tmp_path / "access.jsonl")
    srv = run_server(
        authenticator=KeyAuthenticator.from_file(keys_file),
        access_log_path=access)
    try:
        call(srv.server_address[1], "GET", "/health", token=FULL_TOKEN)
    finally:
        srv.shutdown()
    assert stat.S_IMODE(os.stat(access).st_mode) == 0o600


def _created_token(capsys):
    for line in capsys.readouterr().out.splitlines():
        if line.startswith("token: "):
            return line.split("token: ", 1)[1].strip()
    raise AssertionError("create did not print a token")


def test_cli_create_list_revoke_round_trip(tmp_path, capsys):
    path = str(tmp_path / "keys.json")
    assert api_keys.main(["--file", path, "create", "--id", "billing",
                          "--name", "Billing service",
                          "--scopes", "read,assess"]) == 0
    token = _created_token(capsys)
    records = load_api_keys(path)
    assert records[0]["token_hash"] == hash_token(token)
    assert token not in open(path, encoding="utf-8").read()

    assert api_keys.main(["--file", path, "list"]) == 0
    listing = capsys.readouterr().out
    assert "billing" in listing and "active" in listing
    assert token not in listing
    assert records[0]["token_hash"] not in listing

    srv = run_server(
        authenticator=KeyAuthenticator.from_file(path))
    try:
        status, _ = call(srv.server_address[1], "GET", "/health",
                         token=token)
        assert status == 200
    finally:
        srv.shutdown()

    assert api_keys.main(["--file", path, "revoke",
                          "--id", "billing"]) == 0
    capsys.readouterr()
    records = load_api_keys(path)
    assert records[0]["status"] == "revoked"  # history preserved
    srv = run_server(
        authenticator=KeyAuthenticator.from_file(path))
    try:
        status, _ = call(srv.server_address[1], "GET", "/health",
                         token=token)
        assert status == 401
    finally:
        srv.shutdown()


def test_cli_create_with_expiry(tmp_path, capsys):
    path = str(tmp_path / "keys.json")
    assert api_keys.main(["--file", path, "create", "--id", "pilot",
                          "--name", "Pilot", "--scopes", "read",
                          "--expires", "2027-01-31"]) == 0
    capsys.readouterr()
    records = load_api_keys(path)
    assert records[0]["expires_at"] == "2027-01-31T23:59:59Z"


def test_cli_validation_errors(tmp_path, capsys):
    path = str(tmp_path / "keys.json")
    assert api_keys.main(["--file", path, "create", "--id", "bad id!",
                          "--name", "X", "--scopes", "read"]) == 2
    assert api_keys.main(["--file", path, "create", "--id", "ok",
                          "--name", "X", "--scopes", "write"]) == 2
    assert api_keys.main(["--file", path, "create", "--id", "ok",
                          "--name", "X", "--scopes", "read",
                          "--expires", "next Tuesday"]) == 2
    assert api_keys.main(["--file", path, "create", "--id", "ok",
                          "--name", "X", "--scopes", "read"]) == 0
    capsys.readouterr()
    # Duplicate id and double revoke are clear errors, not writes.
    assert api_keys.main(["--file", path, "create", "--id", "ok",
                          "--name", "Y", "--scopes", "read"]) == 2
    assert api_keys.main(["--file", path, "revoke",
                          "--id", "missing"]) == 2
    assert api_keys.main(["--file", path, "revoke", "--id", "ok"]) == 0
    assert api_keys.main(["--file", path, "revoke", "--id", "ok"]) == 2
    assert "error" in capsys.readouterr().err


def test_key_file_reload_picks_up_revocation(tmp_path):
    path = str(tmp_path / "keys.json")
    api_keys.write_api_keys(path, [
        _record("svc", "Service", FULL_TOKEN, ["read", "assess"])])
    auth = KeyAuthenticator.from_file(path)
    assert auth.authorize(FULL_TOKEN) is not None
    api_keys.write_api_keys(path, [
        _record("svc", "Service", FULL_TOKEN, ["read", "assess"],
                status="revoked")])
    assert auth.authorize(FULL_TOKEN) is None
    assert auth.lookup(FULL_TOKEN) == {"id": "svc", "name": "Service"}


def test_key_file_reload_fails_closed_on_corrupt_file(tmp_path):
    path = str(tmp_path / "keys.json")
    api_keys.write_api_keys(path, [
        _record("svc", "Service", FULL_TOKEN, ["read", "assess"])])
    auth = KeyAuthenticator.from_file(path)
    assert auth.authorize(FULL_TOKEN) is not None
    with open(path, "w") as fh:
        fh.write("{not json")
    assert auth.authorize(FULL_TOKEN) is None
    api_keys.write_api_keys(path, [
        _record("svc", "Service", FULL_TOKEN, ["read", "assess"])])
    assert auth.authorize(FULL_TOKEN) is not None
