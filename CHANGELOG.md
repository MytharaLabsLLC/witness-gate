# Changelog

All notable changes to the Witness Gate SDK are recorded here.

Versioning is calendar-based: `YYYY.N`, where N is the release number
within the year. The package version and the rubric version are
separate numbers on purpose: the SDK can gain features without the
judging rules changing, and a rubric change is always called out in
its own entry, with the assessors' own version and effective date
(`soul_cradle.assessors.rubric_inventory()` reports them at runtime).
The MCP server also reports a version in its server info (0.2.0);
that number tracks the MCP tool surface only and is governed by
neither the package version nor the rubric version.
A release that changes any verdict behavior says so in its entry, in
plain words, before anything else.

## 2026.8 (2026-12-06, release candidate)

**This release changes verdict behavior, in plain words first:** an
action whose evidence packet is missing fields the rubrics require no
longer clears. In 2026.7 such a packet could clear by universal
abstention; it now returns FLAGGED with a
`panel.insufficient_evidence` finding naming the missing fields.
Critical BLOCKED verdicts are unchanged and are never downgraded by
the new rule.

Also in this release: signed anchors gain an external rollback pin
(`pin_path`), so a ledger rolled back to an earlier genuine state
fails anchored verification; an opt-in strict provenance mode
(`require_provenance=True`) under which actor-asserted values for
critical fields carry no weight toward clearance; the as-if hold
path (`Gate.assess()`), rehearsal plus benevolence-bound deeper
questioning on holds; and the founder's shadow benevolence matrix
(calculate_delta v2026.2) ported into `soul_cradle/benevolence.py`.
Full detail and honest limits: RELEASE-NOTES.md. Suite: 215 passed.

## 2026.7 (2026-12-03)

A record-integrity fix. Verdict behavior is unchanged: the built-in
rubrics, the panel logic, and the policy pack semantics are exactly
as they were in 2026.6.

- Fixed a chain-breaking defect in the sealed ledger. When calls
  carrying a per-request policy pack were mixed with plain calls
  against one ledger, the server judged each policy call through a
  second gate instance over the same ledger, and each instance
  trusted the chain head it had read when it was constructed.
  After a policy call sealed its entry, the server gate's next
  entry pointed its prev_hash at the entry before it, and the
  record failed verification from that entry onward. Verdicts were
  never affected; the record was. A gate now reads the chain head
  from the ledger file itself at seal time
  (Gate._ledger_tail_hash), so any number of gate instances over
  one ledger seal against the true tail. Found by the 2026.6 test
  bench proof run, 2026-12-02.
- Five regression tests (tests/test_shared_ledger_chain.py) pin
  the failing sequences: interleaved seals across gate instances
  in both construction orders, a tamper check on a mixed ledger,
  and the same mix end to end through the HTTP server. Each fails
  on the 2026.6 code and passes here. The suite is now 167 tests.

## 2026.6 (2026-11-30)

Security hardening on the server surfaces. Verdict behavior is
unchanged: the built-in rubrics, the panel logic, and the policy
pack semantics are exactly as they were in 2026.5.

- The HTTP server (soul_cradle.gate_server) now supports named,
  scoped, revocable API identities for production use. A JSON key
  file (WITNESS_GATE_API_KEYS_FILE or --api-keys-file) holds one
  record per identity: id, name, the SHA-256 hash of its token
  (plaintext tokens are never stored or logged), scopes, status
  (active or revoked), creation time, and an optional expiry.
  Presented tokens are hashed and compared in constant time. A
  missing, unknown, revoked, or expired key gets a 401 and is
  never judged; an authenticated key without the route's scope
  gets a 403. Scopes: "read" covers GET /health, /rubrics, and
  /policy; "assess" covers POST /assess and /check. A configured
  key file is authoritative, and a missing, unreadable, malformed,
  or empty key file refuses startup instead of falling back.
- Key administration CLI (soul_cradle.api_keys, also installed as
  witness-gate-api-keys): create generates a token with the
  secrets module and prints it exactly once, storing only its
  hash; list shows metadata only, never tokens or hashes; revoke
  flips a key to revoked and preserves its history. Ids, scopes,
  and expiry dates are validated, and the key file is written at
  0600.
- Key files are live: a running server reloads the key file when
  it changes, so a revocation or a new key takes effect without a
  restart. A reload that fails validation authenticates nothing
  until a valid file replaces it (fail closed).
- Token generator (soul_cradle.token_gen, also installed as
  witness-gate-token): one command makes the credential a server
  needs. Plain, it prints a fresh bootstrap token for
  WITNESS_GATE_TOKEN; with --keys-file, --id, and --name it
  creates a named key in the file through the same store the
  admin CLI uses. Tokens come from the secrets module and are
  shown exactly once. The examples page now carries
  --allow-unauthenticated on its local try-it launch line, so the
  documented quick run works as written, with the flag's local
  only meaning stated on the page.
- The web review console (soul_cradle.review_web) now enforces
  the same rule as the other servers: widening --host beyond
  loopback requires an access token (WITNESS_GATE_REVIEW_TOKEN)
  and refuses to start without one; with a token set, every
  /api/* route requires it and the page prompts for it once.
- Access audit log: every HTTP request, authenticated or
  rejected, appends one JSONL record with the time, the identity
  id and name when known (refused requests still name the key
  they carried), the method, path, HTTP status, and remote
  address. It never records the token, its hash, the request
  body, or the evidence. The default path is
  <ledger>.access.jsonl when a ledger is configured;
  --access-log chooses another path and --no-access-log turns it
  off. The file is written at 0600 through the same private
  append helper as the ledger. Fail-closed: if an assessment's
  access record cannot be written, the verdict is withheld with
  a 503, so no judgment is released unaccounted.
- The HTTP server also still authenticates callers with the
  single bearer token read from the WITNESS_GATE_TOKEN
  environment variable, compared in constant time. That token is
  now the bootstrap and legacy identity only: it applies when no
  key file is configured, carries read and assess scope under
  the fixed id "primary-service", and cannot say which caller
  acted or be revoked per caller, so production deployments
  should use named keys. Startup fails closed: with no
  credentials configured the server refuses to start, unless
  --allow-unauthenticated is passed, which prints a loud warning
  that authentication is off. The startup banner now states the
  scheme (http or https) and whether auth is on.
- The HTTP server serves HTTPS when --cert and --key (PEM files)
  are given together, TLS 1.2 or newer; half a pair, or a pair
  that will not load, is a refusal to start. SECURITY.md documents
  the mechanism, a self-signed certificate recipe for local
  deployments, and the honest limits (a named key is still a
  bearer credential, only as strong as the secrecy of its token
  and the care taken with the key file).
- The MCP server is stdio-only and unchanged on the wire: that
  transport carries no credentials, so its access boundary is the
  local account that launches it. SECURITY.md now says so plainly
  instead of grouping it with the network surfaces.
- Record files at rest: the judgment ledger, the standing
  audit log, the HTTP access log, and the API key file are
  created with 0600 permissions on POSIX systems, and an existing
  file with wider permissions is tightened to 0600 on the next
  append. Contents are not encrypted, and ledger verification is
  unaffected.
- Tests: 162 passing, up from 121 in 2026.5 (41 new: token
  enforcement, fail-closed startup, the flag, TLS from a generated
  self-signed certificate, record-file permissions, named-key
  success and refusal paths, scope enforcement, key-file startup
  failures, key-file hot reload, legacy fallback, access-log
  contents and secrecy, the key administration CLI, the token
  generator, and review console token enforcement).

## 2026.5 (2026-11-27)

An addition, not a correction. Verdict behavior is unchanged: the
built-in rubrics, the panel logic, and the policy pack semantics
are exactly as they were in 2026.4. This release widens the
surfaces and the operator tooling around the same judgment.

- Policy packs now configure on both servers. `witness-gate`
  (HTTP) and `witness-gate-mcp` accept `--policy pack.json` at
  startup, or a pack as a JSON object on a single request, which
  judges that request only. `GET /policy` reports the pack a
  server carries, and every response carries the applied pack's
  name, version, and sha256. Packs are accepted as JSON objects,
  never as file paths, on both surfaces. An invalid pack fails
  closed: the server refuses to start, or the request is refused
  with nothing judged.
- New ledger reader: `witness-gate-ledger` (or
  `python -m soul_cradle.ledger_report`) verifies a sealed
  ledger's full hash chain, prints a one line verdict, and writes
  a readable Markdown report, one section per entry, naming the
  first broken entry when the chain fails. Its verification is
  the library's own chain computation, exposed as
  `verify_ledger_detailed` in `soul_cradle.plug`, so the reader
  cannot disagree with `verify_ledger`.
- Container form: a `Dockerfile` and `CONTAINER.md` ship the
  HTTP service as a container, with the plain venv equivalent
  documented alongside.
- Benchmarks: `benchmarks/scale.py` with dated results in
  `benchmarks/RESULTS-2026-11-27.md`: sustained 3,120 checks per
  second (median 0.294 ms per sealed check) and ledger growth to
  1,000,000 entries with a 69.9 second full verification,
  measured on a throttled shared VM and labeled there as a floor
  for real hardware, not a ceiling.
- Paper ring: `DILIGENCE.md` (the verified facts about the gate,
  with dates) and `SUPPORT.md` (support terms, headed as a draft
  that is not in force), plus two starter policy packs,
  `examples/policy-nist-ai-rmf.json` and
  `examples/policy-eu-ai-act.json`, each labeled a starter
  template, not legal advice.
- Tests: 121 passing, up from 108 in 2026.4 (9 new server policy
  tests, 4 new ledger reader tests).

## 2026.4 (2026-11-26)

An addition, not a correction. Verdict behavior is unchanged for
any gate that does not configure a policy pack: the built-in
rubrics, the panel logic, and every verdict of 2026.3 are exactly
as they were. For a gate that does configure a pack, verdicts can
only move in one direction, toward more findings, never fewer.

- New module `soul_cradle.policy`: customer policy packs. A pack
  is a JSON file of rules (one of the eight witnesses, one evidence
  key, one operator, one severity, one finding text) that judge
  alongside the built-in rubric as data, with no code changes.
  Operators: equals, not_equals, in, not_in, exists, missing, gt,
  gte, lt, lte, contains. Policy findings are marked in the result
  with check_id `policy:<pack>:<rule id>` and flow through the
  existing panel verdict logic.
- The floor is not negotiable, by construction: a pack can only
  add findings. It cannot suppress, clear, or downgrade a built-in
  finding, there is no pack syntax for removing a built-in check,
  and the three built-in criticals block regardless of any pack.
- Loading fails closed: strict validation (malformed JSON, unknown
  assessor or operator, bad severity, duplicate rule id, misused
  value) raises `PolicyError`, and a `Gate` configured with a pack
  that cannot load refuses to be constructed.
- `Gate` gains an optional `policy` argument (file path, dict, or
  loaded `PolicyPack`). Every entry sealed by a gate carrying a
  pack records the pack's name, version, and the sha256 of its
  canonical form, inside the sealed body. Ledgers written before
  this release verify unchanged, policy-era entries verify, and a
  chain can continue across the boundary; all three directions
  are covered by tests in `tests/test_policy.py`, including a
  fixture ledger sealed by the 2026.3 code.
- Worked example: `examples/customer-policy.json` (a fictional
  regulated shop) and `examples/policy_quickstart.py`, which runs
  a clear, a policy block, and a built-in floor block end to end.
  README gains a "Bring your own law" section.

## 2026.3 (2026-11-26)

Corrections only; no verdict behavior changes. The judging core, the
rubrics, and every verdict the panel can return are exactly as in
2026.2. What changed is that three places where the documentation,
and one export, disagreed with the shipped behavior now agree with
it. All three were found by a full function test of the package
against its own documentation.

- The quick-start example in README.md and in the `soul_cradle.plug`
  module docstring showed a four-key evidence packet and promised
  the decorated function would run, judged first, then run. That
  packet in fact returns `contested` and raises `HeldForReview`;
  the function never runs. The examples now pass the complete
  evidence packet, in the style of `examples/quickstart.py`, and
  run as documented.
- The claim "missing evidence fails closed" was stated without its
  condition in README.md, in the `soul_cradle.evidence` docstring,
  and in the `witness_gate_assess` MCP tool description. The shipped
  behavior, now stated everywhere the claim appears: fail-closed
  applies per assessor once the evidence engages that assessor (at
  least one of its evidence keys present), and a packet that
  engages no assessor is cleared by universal abstention.
- `soul_cradle.export.to_csv` read `assessor_id` and `verdict` keys
  that panel dissent entries do not carry, so the dissent column of
  a CSV export rendered as `None:None` for every dissenting entry.
  It now renders the dissent from the keys the panel actually
  records (`flagged_by`, the finding's `check_id`, `severity`, and
  `observed` value, `finding_count`, `cleared_by`, `abstained`),
  and the test suite asserts the dissent content of a CSV export.
- The `soul_cradle.plug` docstring named a `BlockedByGate`
  exception; the exception is `GateBlocked`. Corrected.

## 2026.2 (2026-11-25)

- Ledger anchoring (`soul_cradle.anchor`, `witness-gate-anchor`):
  the ledger's hash chain catches edits to entries, but a full
  rewrite of the file would regenerate a self-consistent chain.
  An anchor pins the ledger's entry count and head hash in a
  separate file, chained to prior anchors and signed with an
  operator key (HMAC-SHA256) kept apart from the ledger, so a
  rewritten or truncated ledger matches no signed anchor. Creating
  an anchor refuses a ledger whose chain does not verify, and
  verification reports entries past the last anchor as an
  unanchored tail rather than failing them. No verdict behavior
  changes; the judging core is untouched.

## 2026.1 (2026-11-24)

The first SDK release: the Gate as an installable, callable package.

- `Gate` plug-and-play wrapper (`soul_cradle.plug`): decorate the
  actions that matter; clear runs, flagged and contested hold for a
  human, blocked refuses with no override. Every judgment is sealed
  in a hash-chained JSONL ledger; `verify_ledger` checks the chain.
- HTTP service (`witness-gate`): `POST /assess`, `GET /health`,
  `GET /rubrics`. Any stack that can make an HTTP request can call
  the court.
- MCP server (`witness-gate-mcp`): four tools over stdio,
  `witness_gate_assess`, `witness_gate_verify_ledger`,
  `witness_gate_review_queue`, and `witness_gate_rubrics`.
- Evidence derivation (`soul_cradle.evidence`): consent is looked up
  in an append-only consent book, never taken from the caller;
  reversibility is derived from the action type.
- Review consoles: terminal (`witness-gate-review`) and web
  (`witness-gate-review-web`). Decisions are sealed in a second
  hash-chained ledger; the judgment ledger is never edited, and a
  blocked judgment can be acknowledged but never approved.
- Export (`witness-gate-export`): the sealed ledger to JSON, CSV, or
  OpenTelemetry-style log records. A ledger whose chain does not
  verify exports nothing.
- Framework adapters (`soul_cradle.adapters`): a LangGraph node, a
  CrewAI tool, and an OpenAI-style function tool, with no added
  dependencies; the package remains standard-library only.
- Proof, measured 2026-11-23 on a shared cloud VM: sub-millisecond
  judgments (mean 0.24 to 0.28 ms across repeated runs of 200
  calls); a 12-case red-team battery with zero escapes.

No verdict behavior changed in this release: the assessors and their
rubrics are the ones the repository has carried since its first
public commit.
