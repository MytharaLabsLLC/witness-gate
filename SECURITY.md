# Security Policy

## Reporting a vulnerability

Email MytharaLabsLLC@yahoo.com with the details. Please do not open
a public issue for a vulnerability until we have had a chance to
look at it. We answer security mail within 5 business days.

## Scope notes

The Witness Gate is a local, standard-library-only Python package.
It makes no network calls of its own.

## The HTTP service

The optional HTTP service (soul_cradle.gate_server) authenticates
callers with bearer credentials, checked in constant time.
Production deployments use named API keys. Point the server at a
key file with the WITNESS_GATE_API_KEYS_FILE environment variable
or --api-keys-file:

    WITNESS_GATE_API_KEYS_FILE=keys.json \
        python -m soul_cradle.gate_server --port 8765

Each key is an identity: an id, a human name, a set of scopes, a
status (active or revoked), a creation time, and an optional
expiry. The file stores only the SHA-256 hash of each token;
presented tokens are hashed and the hashes compared. Administer
keys with the bundled CLI (or the witness-gate-api-keys script):

    python -m soul_cradle.api_keys --file keys.json create \
        --id billing --name "Billing service" --scopes read,assess
    python -m soul_cradle.api_keys --file keys.json list
    python -m soul_cradle.api_keys --file keys.json revoke --id billing

Create prints the plaintext token exactly once; it is never
stored, logged, or recoverable. List shows metadata only. Revoke
takes effect at once and keeps the record for history: running
servers reload the key file when it changes, so revocation lands
without a restart, and a key file that fails validation on reload
authenticates nothing until it is fixed. The key
file is written owner-only (0600); guard it like a password file,
because anyone who can read a token acts as that identity until
the key is revoked or expires. Rotate a key by creating its
replacement, switching the caller over, and revoking the old key.

Scopes are coarse on purpose: "read" covers GET /health, /rubrics,
and /policy; "assess" covers POST /assess and /check. A missing,
unknown, revoked, or expired key gets a 401 and is never judged;
an authenticated key without the route's scope gets a 403. A
configured key file is authoritative, and a missing, unreadable,
malformed, or empty key file refuses startup rather than falling
back to anything weaker.

When no key file is configured, WITNESS_GATE_TOKEN remains as a
bootstrap and legacy identity: one shared secret with full scope
under the id "primary-service". It cannot say which caller acted,
cannot be scoped, and cannot be revoked for one caller only, so
prefer named keys wherever more than one caller exists. With
neither configured the server refuses to start. The only way to
run it open is the explicit --allow-unauthenticated flag, which
prints a loud startup warning that authentication is off; it
exists for local development on a trusted machine, nothing else,
and a configured key file overrides it.

Every request, authenticated or rejected, is recorded in an
access audit log: one JSON line with the time, the identity id
and name when known (a refused request still names the key it
carried, so revoked or under-scoped attempts stay attributable),
the method, path, HTTP status, and remote address. It never
records the token, its hash, the request body, or the evidence.
The log defaults to <ledger>.access.jsonl when a ledger is
configured; --access-log chooses the path and --no-access-log
turns it off. The file is created owner-only (0600). If an
assessment's access record cannot be written, the verdict is
withheld with a 503: the gate does not release judgments it
cannot account for.

Pass --cert and --key (PEM files) to serve HTTPS instead of HTTP;
the server then requires TLS 1.2 or newer. For a local deployment,
a self-signed certificate is enough to encrypt the traffic:

    openssl req -x509 -newkey rsa:2048 -keyout key.pem \
        -out cert.pem -days 365 -nodes -subj "/CN=localhost"

    WITNESS_GATE_API_KEYS_FILE=keys.json \
        python -m soul_cradle.gate_server \
        --cert cert.pem --key key.pem

Honest limits: a named key is still a bearer credential. The
identity is only as strong as the secrecy of its token and the
care taken with the key file, and the server does not distinguish
two callers who share one key; give each caller its own. A
self-signed certificate encrypts the traffic but does not by
itself prove the server's identity to clients; pin it, or use a
certificate your clients trust, where that matters.

## The MCP server

The MCP server (soul_cradle.mcp_server) speaks JSON-RPC over stdio
only. That transport has no network listener and no credential
channel, so there is no token on it: the access boundary is the
local account that can launch the process. Run it only under an
account you trust to ask for judgments.

## The review console

The web review console binds to 127.0.0.1 by default. Widening
--host beyond loopback requires an access token
(WITNESS_GATE_REVIEW_TOKEN): without one the server refuses to
start, and with one every /api/* route requires it as a bearer
token (the page itself stays open and prompts for the token when
a call is refused). On loopback with no token set it runs as a
single local user tool; run it on the machine that holds the
ledger.

## Record files at rest

The judgment ledger, the standing audit log, the HTTP access log,
and the API key file are created with 0600 permissions (owner
read and write only) on POSIX systems, and an existing file found
with wider permissions is tightened to 0600 when the package next
appends to it. Their contents are not encrypted; the control is
file permissions, nothing more.

The ledger's hash chain and the optional signed anchoring prove a
record unaltered. They do not prove a record true, and they do not
protect a ledger whose writer and verifier are the same unchecked
party. The anchor key is the root of trust for anchoring; guard it
like one.

## Supported versions

Only the latest calendar release (see CHANGELOG.md) receives fixes.
