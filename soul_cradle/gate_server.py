"""The Witness Gate as a local HTTP service: callable from any stack.

The panel is Python. Agents are not all Python. This module serves the
gate over plain HTTP with a JSON contract, so any language, framework,
or tool that can make an HTTP request can put an action before the
witnesses:

    POST /assess
    {"action": "Send the weekly report",
     "evidence": {"principal_consent": true, "fully_disclosed": true,
                  "reversible": true, "deception_involved": false}}

    -> 200 {"verdict": "clear" | "flagged" | "contested" | "blocked",
            "note": "...", "dissent": [...], "judgments": [...]}

    GET /health   -> {"ok": true, "service": "witness-gate"}
    GET /rubrics  -> every assessor rubric, version, and source
    GET /policy   -> the policy pack this server applies, if any

Customer policy packs (see soul_cradle.policy) work here exactly as
they do in the Python API, in two ways. Start the server with
--policy pack.json and that pack judges every request. Or send one
pack as a JSON object in a single request's "policy" field and it
judges that request only, replacing any server pack for that call.
Policy findings carry "policy:<pack>:<rule>" check ids, the applied
pack's name, version, and sha256 are reported in the response's
"policy" field and sealed into the ledger entry, and an invalid pack
fails closed: a bad --policy file stops the server from starting, and
a bad per-request pack gets a 400 with nothing judged. A pack is
accepted only as a JSON object, never as a file path; the server does
not read files on a caller's say-so.

Run it inside your own environment:

    WITNESS_GATE_API_KEYS_FILE=keys.json \
        python -m soul_cradle.gate_server \
        --port 8765 --ledger gate-ledger.jsonl \
        --policy customer-policy.json

Callers authenticate with a bearer credential
(Authorization: Bearer <token>). Production deployments use named
API keys: a JSON key file (WITNESS_GATE_API_KEYS_FILE or
--api-keys-file, administered with soul_cradle.api_keys) in which
each identity has an id, a name, scopes, a status, and an optional
expiry, and only the SHA-256 hash of each token is stored. The
"read" scope covers the GET routes, the "assess" scope covers
POST /assess and /check. A missing, unknown, revoked, or expired
key gets a 401 and is never judged; an authenticated key without
the route's scope gets a 403. When a key file is configured it is
authoritative, and a missing, unreadable, malformed, or empty key
file refuses startup rather than falling back to anything weaker.

With no key file, WITNESS_GATE_TOKEN remains as a bootstrap and
legacy identity: one shared secret with full scope under the id
"primary-service". Prefer named keys wherever more than one caller
exists, because a shared secret cannot say who called, cannot be
scoped, and cannot be revoked for one caller only. With neither
configured the server refuses to start, unless
--allow-unauthenticated is passed for local development, which
prints a loud warning that anyone who can reach the port can ask
for judgments. Pass --cert and --key (PEM files) to serve HTTPS
instead of HTTP, TLS 1.2 or newer.

Every request, authenticated or rejected, is written to an access
log (default <ledger>.access.jsonl when a ledger is configured;
--access-log chooses the path, --no-access-log turns it off). The
record carries the time, the identity id and name when known, the
method, path, status, and remote address; never the token, its
hash, the request body, or the evidence. If an assessment's access
record cannot be written, the verdict is withheld with a 503: the
gate does not release judgments it cannot account for.

It binds to 127.0.0.1 by default. Widen --host only on a network you
control. Every judgment is sealed in the ledger when one is
configured. The service
judges and seals; enforcement stays with the caller, the same split as
the Python API: clear means run it, flagged or contested means a human
decides, blocked means refuse it, and no caller setting turns a block
into a pass.

Standard library only, like the rest of the package.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from ._files import open_append_private
from .api_keys import (API_KEYS_ENV, ApiKeysError, KeyAuthenticator,
                       LegacyAuthenticator)
from .assessors import rubric_inventory
from .plug import Gate
from .policy import PolicyError

SERVICE = "witness-gate"
TOKEN_ENV = "WITNESS_GATE_TOKEN"
READ_ROUTES = ("/health", "/rubrics", "/policy")
ASSESS_ROUTES = ("/assess", "/check")


def _scoped_gate(base: Gate, policy) -> Gate:
    """A gate identical to base but carrying the given policy pack.

    Construction validates the pack through load_policy, so a bad
    pack raises PolicyError here and no judgment is ever issued
    without the law that was asked for.
    """
    return Gate(
        operator=base.operator,
        ledger_path=base.ledger_path,
        on_hold=base.on_hold,
        default_evidence=base.default_evidence,
        actor=base.actor,
        policy=policy,
    )


class AccessLog:
    """The HTTP access audit log: one JSONL record per request.

    Records the time, the identity id and name when known, the
    method, path, HTTP status, and remote address. Never the
    token, its hash, the request body, or the evidence. Written
    through the package's private append helper, so the file is
    owner-only (0600) on POSIX systems.
    """

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    def record(self, identity: Optional[dict], method: str,
               path: str, status: int, remote: str) -> bool:
        entry = {
            "at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "identity_id": identity.get("id") if identity else None,
            "identity_name": identity.get("name") if identity else None,
            "method": method,
            "path": path,
            "status": status,
            "remote": remote,
        }
        try:
            with self._lock:
                with open_append_private(self.path) as fh:
                    fh.write(json.dumps(entry) + "\n")
            return True
        except OSError:
            return False


def make_handler(gate: Gate, token: Optional[str] = None,
                 authenticator=None,
                 access_log: Optional[AccessLog] = None):
    if authenticator is None and token is not None:
        authenticator = LegacyAuthenticator(token)
    # One lock around gate resolution and judgment: a per-request
    # gate seals into the same ledger as the server gate, and the
    # hash chain only stays truthful if seals never interleave.
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep stdout clean
            pass

        def _send(self, code: int, payload: dict, headers=None):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _presented_token(self) -> Optional[str]:
            header = self.headers.get("Authorization") or ""
            scheme, _, presented = header.partition(" ")
            if scheme.lower() != "bearer" or not presented:
                return None
            return presented

        def _check_auth(self, scope: Optional[str]):
            """(allowed, status, identity-for-the-log).

            With no authenticator the operator deliberately runs
            open (the CLI refuses that posture unless explicitly
            flagged) and every request is allowed. Otherwise a
            missing, unknown, revoked, or expired credential is a
            401, and an authenticated identity without the route's
            scope is a 403. The log identity names the key a token
            belongs to when it is known, even when the request is
            refused, so a revoked key's attempts stay attributable.
            """
            if authenticator is None:
                return True, 200, None
            presented = self._presented_token()
            known = authenticator.lookup(presented) \
                if presented is not None else None
            identity = authenticator.authorize(presented) \
                if presented is not None else None
            if identity is None:
                return False, 401, known
            who = {"id": identity.id, "name": identity.name}
            if scope is not None and not identity.has_scope(scope):
                return False, 403, who
            return True, 200, who

        def _finish(self, code: int, payload: dict,
                    who: Optional[dict], assess_route: bool):
            """Write the access record, then send the response.

            Fail closed on assessments: if the access record for a
            judgment cannot be written, the verdict is withheld
            with a 503 rather than released unaccounted. The
            judgment may already be sealed in the ledger; what the
            caller never gets is a verdict it could act on.
            Rejections and reads are already closed or harmless, so
            a logging failure does not change their responses.
            """
            if access_log is not None:
                remote = self.client_address[0] \
                    if self.client_address else ""
                written = access_log.record(who, self.command,
                                            self.path, code, remote)
                if not written and assess_route and code == 200:
                    code = 503
                    payload = {"error": "access log unavailable; "
                                        "verdict withheld"}
            headers = {"WWW-Authenticate": "Bearer"} if code == 401 \
                else None
            self._send(code, payload, headers)

        def do_GET(self):
            scope = "read" if self.path in READ_ROUTES else None
            allowed, status, who = self._check_auth(scope)
            if not allowed:
                payload = {"error": "unauthorized"} if status == 401 \
                    else {"error": "forbidden",
                          "detail": "this identity lacks the "
                                    "'read' scope"}
                self._finish(status, payload, who, assess_route=False)
                return
            if self.path == "/health":
                code, payload = 200, {"ok": True, "service": SERVICE}
            elif self.path == "/rubrics":
                code, payload = 200, {"rubrics": rubric_inventory()}
            elif self.path == "/policy":
                pack = gate.policy_pack
                code, payload = 200, {
                    "service": SERVICE,
                    "policy": pack.identity() if pack is not None else None,
                }
            else:
                code, payload = 404, {"error": "not found"}
            self._finish(code, payload, who, assess_route=False)

        def do_POST(self):
            scope = "assess" if self.path in ASSESS_ROUTES else None
            allowed, status, who = self._check_auth(scope)
            if not allowed:
                payload = {"error": "unauthorized"} if status == 401 \
                    else {"error": "forbidden",
                          "detail": "this identity lacks the "
                                    "'assess' scope"}
                self._finish(status, payload, who,
                             assess_route=scope is not None)
                return
            if self.path not in ASSESS_ROUTES:
                self._finish(404, {"error": "not found"}, who,
                             assess_route=False)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw.decode() or "{}")
                action = body["action"]
                evidence = body.get("evidence") or {}
                if not isinstance(action, str) or not isinstance(evidence, dict):
                    raise ValueError("action must be a string, evidence an object")
            except Exception as exc:
                self._finish(400, {"error": f"bad request: {exc}"},
                             who, assess_route=True)
                return
            with lock:
                judge = gate
                if "policy" in body:
                    pack = body["policy"]
                    if not isinstance(pack, dict):
                        self._finish(
                            400, {"error": "bad request: policy must "
                                           "be a policy pack object"},
                            who, assess_route=True)
                        return
                    try:
                        judge = _scoped_gate(gate, pack)
                    except PolicyError as exc:
                        self._finish(
                            400, {"error": f"invalid policy pack: {exc}"},
                            who, assess_route=True)
                        return
                result = judge.check(action, evidence)
            payload = result.to_dict()
            payload["service"] = SERVICE
            pack = judge.policy_pack
            payload["policy"] = pack.identity() if pack is not None else None
            self._finish(200, payload, who, assess_route=True)

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8765,
          gate: Optional[Gate] = None, token: Optional[str] = None,
          ssl_context: Optional[ssl.SSLContext] = None,
          authenticator=None, access_log_path: Optional[str] = None
          ) -> ThreadingHTTPServer:
    if token is not None and authenticator is not None:
        raise ValueError("pass either a legacy token or an "
                         "authenticator, not both")
    gate = gate or Gate(operator="gate-server")
    access_log = AccessLog(access_log_path) \
        if access_log_path is not None else None
    handler = make_handler(gate, token, authenticator=authenticator,
                           access_log=access_log)
    server = ThreadingHTTPServer((host, port), handler)
    if ssl_context is not None:
        server.socket = ssl_context.wrap_socket(server.socket,
                                                server_side=True)
    return server


def _resolve_token(allow_unauthenticated: bool) -> Optional[str]:
    """The bearer token from the environment, or a refusal to start.

    Fail closed: with no token configured and no explicit
    --allow-unauthenticated flag, the server does not start. The
    flag exists for local development on a trusted machine, and
    saying so out loud is part of its cost.
    """
    token = os.environ.get(TOKEN_ENV) or None
    if token:
        return token
    if not allow_unauthenticated:
        print(f"{SERVICE}: refusing to start: no bearer token "
              f"configured. Set {TOKEN_ENV} in the environment, or "
              f"pass --allow-unauthenticated to run without "
              f"authentication (local development only).",
              file=sys.stderr)
        sys.exit(2)
    print(f"WARNING: {SERVICE}: authentication is OFF. No {TOKEN_ENV} "
          f"is set and --allow-unauthenticated was passed, so anyone "
          f"who can reach this port can ask for judgments. Do not "
          f"expose this server beyond a trusted local machine.",
          file=sys.stderr)
    return None


def _resolve_auth(api_keys_file: Optional[str],
                  allow_unauthenticated: bool):
    """(authenticator, legacy token, banner note) for startup.

    A configured key file is authoritative: it loads strictly and
    any problem with it is a refusal to start, never a silent
    fallback to the legacy token or to open running. Without a key
    file, the legacy WITNESS_GATE_TOKEN resolution applies exactly
    as before.
    """
    key_file = api_keys_file or os.environ.get(API_KEYS_ENV) or None
    if key_file:
        try:
            authenticator = KeyAuthenticator.from_file(key_file)
        except ApiKeysError as exc:
            print(f"{SERVICE}: refusing to start: {exc}",
                  file=sys.stderr)
            sys.exit(2)
        note = (f"auth: on (named API keys from {key_file}: "
                f"{authenticator.active} active of "
                f"{authenticator.total})")
        return authenticator, None, note
    token = _resolve_token(allow_unauthenticated)
    if token:
        return None, token, "auth: on (bearer token)"
    return None, None, "auth: OFF (unauthenticated)"


def _build_ssl_context(cert: str, key: str) -> ssl.SSLContext:
    """A server TLS context, TLS 1.2 minimum.

    Raises ssl.SSLError or OSError on an unreadable or mismatched
    pair; the caller turns that into a refusal to start.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile=cert, keyfile=key)
    return context


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gate_server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--ledger", default=None,
                        help="path to the sealed judgment ledger (JSONL)")
    parser.add_argument("--operator", default="gate-server")
    parser.add_argument("--policy", default=None,
                        help="path to a customer policy pack (JSON) "
                             "applied to every judgment")
    parser.add_argument("--allow-unauthenticated", action="store_true",
                        help="run without authentication (local "
                             "development only; prints a loud "
                             "warning; ignored when a key file is "
                             "configured)")
    parser.add_argument("--api-keys-file", default=None,
                        help="path to a named API key file (JSON); "
                             f"overrides {API_KEYS_ENV} and makes "
                             f"{TOKEN_ENV} inactive")
    parser.add_argument("--access-log", default=None,
                        help="path to the access audit log (JSONL); "
                             "defaults to <ledger>.access.jsonl when "
                             "a ledger is configured")
    parser.add_argument("--no-access-log", action="store_true",
                        help="do not write an access audit log")
    parser.add_argument("--cert", default=None,
                        help="PEM certificate file; with --key, serve "
                             "HTTPS instead of HTTP")
    parser.add_argument("--key", default=None,
                        help="PEM private key file for --cert")
    args = parser.parse_args(argv)
    try:
        gate = Gate(operator=args.operator, ledger_path=args.ledger,
                    policy=args.policy)
    except PolicyError as exc:
        # Fail closed: no law loaded, no server. A gate that cannot
        # load its pack must never come up judging bare.
        print(f"{SERVICE}: refusing to start: {exc}", file=sys.stderr)
        sys.exit(2)
    authenticator, token, auth_note = _resolve_auth(
        args.api_keys_file, args.allow_unauthenticated)
    access_log_path = None
    if not args.no_access_log:
        access_log_path = args.access_log
        if access_log_path is None and args.ledger:
            access_log_path = args.ledger + ".access.jsonl"
    if access_log_path is not None:
        try:
            # Probe once at startup: an access log that cannot be
            # written is a refusal to start, not a surprise later.
            with open_append_private(access_log_path):
                pass
        except OSError as exc:
            print(f"{SERVICE}: refusing to start: cannot write the "
                  f"access log {access_log_path}: {exc}",
                  file=sys.stderr)
            sys.exit(2)
    if bool(args.cert) != bool(args.key):
        # Fail closed: half a TLS configuration serves nothing.
        print(f"{SERVICE}: refusing to start: --cert and --key must "
              f"be given together.", file=sys.stderr)
        sys.exit(2)
    ssl_context = None
    if args.cert:
        try:
            ssl_context = _build_ssl_context(args.cert, args.key)
        except (ssl.SSLError, OSError) as exc:
            print(f"{SERVICE}: refusing to start: could not load the "
                  f"TLS certificate: {exc}", file=sys.stderr)
            sys.exit(2)
    serve_kwargs = {"token": token, "ssl_context": ssl_context}
    if authenticator is not None:
        serve_kwargs["authenticator"] = authenticator
    if access_log_path is not None:
        serve_kwargs["access_log_path"] = access_log_path
    server = serve(args.host, args.port, gate, **serve_kwargs)
    scheme = "https" if ssl_context is not None else "http"
    log_note = f"; access log: {access_log_path}" \
        if access_log_path is not None else ""
    print(f"{SERVICE} listening on {scheme}://{args.host}:{args.port} "
          f"(POST /assess, GET /health, GET /rubrics, GET /policy; "
          f"{auth_note}{log_note})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
