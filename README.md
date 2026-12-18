# Witness Gate

[![tests](https://github.com/MytharaLabsLLC/witness-gate/actions/workflows/tests.yml/badge.svg)](https://github.com/MytharaLabsLLC/witness-gate/actions/workflows/tests.yml)

Your agent is about to send, pay, delete, or publish. This gate judges
the action first, against evidence, and seals the verdict in a
hash-chained record that never leaves your building. A block cannot be
overridden by the caller, the framework, or a callback.

**Current release: 2026.8 (December 17, 2026).**

**Measured, not promised:** 215 tests passing, in CI on Python 3.10,
3.11, and 3.12 · a 12-packet adversarial battery with zero escapes ·
sub-millisecond judgments (see *Proof, measured*) · zero dependencies ·
Apache-2.0.

An accountable-AI trust layer: **eight evidence-fed witness assessors** (fail-closed on the evidence that engages them, abstaining where it does not), **tamper-evident hash-chained attestation records**, and a **preserved dissent panel**. Self-contained Python, standard library only.

## What it is

A gate that sits between an AI agent's proposed action and the action itself:

1. **Eight witnesses** (`soul_cradle/assessors.py`) — each a versioned rubric over *observable evidence* about a proposed action. Each assessor reads only the evidence keys its rubric declares, **abstains when its domain is not engaged** (humility, not guessing), **flags with the evidence cited** when a check fails or when evidence an engaged assessor needs is missing (fail-closed: an assessor is engaged once at least one of its evidence keys is present, and from that point missing evidence is itself a finding, never a pass; and since release 2026.8 a packet that presents none of the required evidence at all is flagged for insufficient evidence, never cleared, because a panel that received nothing has nothing to clear on), and **seals every judgment with a content hash**.
2. **The emotional chain** (`soul_cradle/emotional_chain.py`) — a tamper-evident chain of witness-attested records. Every entry carries the witnesses' sealed judgments chained alongside it. Disagreement is **preserved, never averaged away**.
3. **The standing matrix** (`soul_cradle/standing.py`) — structural law for who may declare what: the wronged declares trespass, a witness declares only what it observed, a stranger declares nothing. Declarations are HMAC-signed, timestamped, and auditable.

The panel's verdicts: `clear` (every engaged assessor cleared), `flagged` (engaged assessors flagged, none cleared — no dissent), `contested` (some flagged, some cleared — **dissent is the signal**), `blocked` (a critical-severity finding — the action is refused, no outvoting).

## The honest contract

- The chain proves a record is **unaltered**. It does not prove the record is **true**. Tamper-evidence is not truth.
- The witnesses attest what they **observed in the report and the evidence given**. They never claim to verify what anyone felt. A person's inner state remains their own; no system verifies it.
- `verified` on a record means exactly this: every engaged witness cleared the attestation on the evidence given — nothing more.

## What it is NOT

This is **not** "emotion AI." It does not detect, infer, or verify emotions or inner states. Under EU AI Act framing, it attests **self-reported records** — the system witnesses what was declared, checks the *action of recording it* against evidence-fed rubrics, and preserves the disagreement for human review. Never marketed as emotion detection.

## Quick start

```bash
pip install git+https://github.com/MytharaLabsLLC/witness-gate
```

```python
from soul_cradle.plug import Gate

gate = Gate(operator="billing-service", ledger_path="gate-ledger.jsonl")

@gate.action(evidence=lambda to, amount: {
    "principal_consent": True,
    "fully_disclosed": True,
    "reversible": amount < 500,
    "deception_involved": False,
    "affected_parties": [to],
    "disproportionate_harm": False,
    "contradicts_commitments": False,
    "sustains_long_term": True,
    "hidden_costs_addressed": True,
    "safe_on_repetition": True,
    "strengthens_relationship": True,
    "precedent_setting": False,
    "variance": "low",
})
def issue_refund(to, amount):
    ...

issue_refund(to="customer-9", amount=120)   # judged first, then run
```

Three steps: create a Gate, decorate the actions that matter, call them.
The wrapper builds the evidence packet from the call's own arguments,
calls the panel, enforces the verdict, and seals every judgment in a
hash-chained ledger (`verify_ledger()` proves it unaltered):

- `clear` — the action runs. A clear requires evidence actually
  presented and judged; a packet with none of the required evidence
  is `flagged` for insufficient evidence, never cleared.
- `flagged` / `contested` — the action does not run; `HeldForReview` is
  raised unless an `on_hold` callback (the human decision point) returns
  an explicit True.
- `blocked` — the action never runs; `GateBlocked` is raised and no
  callback can override a critical witness.

## The judgment core, directly

The wrapper sits on `panel()`, which you can also call yourself:

```python
from soul_cradle.assessors import panel
from soul_cradle.emotional_chain import EmotionalChain

evidence = {
    "principal_consent": True,
    "fully_disclosed": True,
    "reversible": True,
    "deception_involved": False,
    # ... see the evidence schema in soul_cradle/assessors.py docstring
}
result = panel("Send the weekly report", evidence)
print(result.verdict)   # clear | flagged | contested | blocked

chain = EmotionalChain(operator="operator")
rec = chain.record(subject_id="user-1", emotion="content", intensity=0.4,
                   context="The report as the subject stated it.",
                   reporter_id="user-1")
ok, details = chain.verify()
```

Tests: `pytest tests/` (zero dependencies).

## The SDK

The gate ships as an installable Python SDK, standard library only:

```bash
pip install git+https://github.com/MytharaLabsLLC/witness-gate
```

That installs the `soul_cradle` package (the Gate, the panel, the
ledger tools) plus seven commands: `witness-gate` (the HTTP service),
`witness-gate-mcp` (the MCP server), `witness-gate-review` and
`witness-gate-review-web` (the review consoles),
`witness-gate-export` (the ledger exporter),
`witness-gate-anchor` (the ledger anchor), and
`witness-gate-ledger` (the ledger reader). `examples/quickstart.py`
is the whole SDK in one file: decorate, call, done. A separate Gate
instance per agent gives each agent its own operator name, ledger,
and default evidence; that is the per-agent policy surface.

## Bring your own law

The gate ships with Mythara's rubric as the floor. A policy pack
adds your organization's own rules on top of that floor, as data,
with no code changes: a JSON file of rules, each naming one of the
eight witnesses, one evidence key, one operator, and a severity.

```json
{
  "pack": "harborlight-claims",
  "version": "1.0",
  "rules": [
    {"id": "data-residency", "assessor": "nemesis",
     "key": "data_residency", "op": "not_equals",
     "value": "on_premises", "severity": "critical",
     "finding": "Claimant data must stay on premises."}
  ]
}
```

Pass the pack when you build the Gate, by file path, dict, or a
loaded `PolicyPack`:

```python
gate = Gate(operator="claims-service", ledger_path="gate-ledger.jsonl",
            policy="customer-policy.json")
```

When a rule's condition matches the evidence, its witness raises a
finding, marked `policy:<pack>:<rule id>`, and the finding flows
through the panel like any other: a critical blocks, lesser findings
flag or contest. Operators: `equals`, `not_equals`, `in`, `not_in`,
`exists`, `missing`, `gt`, `gte`, `lt`, `lte`, `contains`.

Three properties hold by construction:

- **The floor is not negotiable.** A pack can only add findings. It
  can never suppress, clear, or downgrade a built-in finding, and
  there is no pack syntax for removing a built-in check. The three
  built-in criticals (deception under eros and hermes, disproportionate
  harm under nemesis) block regardless of any pack. A pack can
  tighten; it can never loosen.
- **Loading fails closed.** Validation is strict: malformed JSON, an
  unknown assessor or operator, a bad severity, or a duplicate rule
  id raises `PolicyError`, and a Gate configured with a pack that
  cannot load refuses to be constructed rather than judge bare.
- **Every judgment names its law.** Packs are versioned, and every
  entry a pack touches is sealed into the ledger with the pack's
  name, version, and the sha256 of its canonical form, so any
  judgment can later be tied to the exact rules that were applied.

A complete worked example, a fictional regulated shop with residency,
transfer-threshold, consent, and sanctioned-destination rules, lives
in `examples/customer-policy.json` and `examples/policy_quickstart.py`.

## Call it from any stack

Python is one caller among many. Run the gate once inside your own
environment and every stack can reach it:

```bash
python -m soul_cradle.api_keys --file keys.json create \
    --id billing --name "Billing service" --scopes read,assess
WITNESS_GATE_API_KEYS_FILE=keys.json witness-gate --port 8765 --ledger gate-ledger.jsonl
```

Callers authenticate as named identities and send their token as
an Authorization: Bearer header. Each key has scopes ("read" for
the GET routes, "assess" for the judgment routes), can carry an
expiry, and can be revoked on its own; only the token's SHA-256
hash is stored, and create prints the token exactly once. A
missing, unknown, revoked, or expired key gets a 401, and a key
without the route's scope gets a 403. The single shared
WITNESS_GATE_TOKEN still works as a bootstrap identity for
one-caller setups, and with no credentials at all the server
refuses to start. Every request is written to an access log
(gate-ledger.jsonl.access.jsonl beside the ledger by default)
naming the identity, the route, and the outcome, never the token.
`POST /assess` with `{"action": "...", "evidence": {...}}` returns
the verdict JSON; `GET /health` and `GET /rubrics` round out the
surface. Agent frameworks that speak the Model Context Protocol skip
HTTP entirely: point the framework at `witness-gate-mcp` and the
agent gets four tools: `witness_gate_assess`,
`witness_gate_verify_ledger`, `witness_gate_review_queue`, and
`witness_gate_rubrics`. Worked clients for curl, JavaScript/
TypeScript, and Go live in `examples/clients.md`.

Policy packs apply on both surfaces, with the same semantics as the
Python API. Start either server with `--policy customer-policy.json`
and the pack judges every request; `GET /policy` reports the pack a
server carries. Or send one pack as a JSON object in a single
request's `policy` field (an HTTP body field, or the
`witness_gate_assess` tool's `policy` argument) and it judges that
request only. The applied pack's name, version, and sha256 come back
in the response's `policy` field and are sealed into the ledger
entry. An invalid pack fails closed on both surfaces: the server
refuses to start, or the request is refused with nothing judged.

## Framework adapters

For the three frameworks agent builders reach for first,
`soul_cradle.adapters` provides the native shape with no added
dependency: `langgraph_node(gate)` is a LangGraph node that writes
the verdict back into state and raises on a block, `crewai_tool(gate)`
is a CrewAI tool that returns the verdict as JSON, and
`openai_function_tool(gate)` returns the OpenAI-style function
definition plus its handler, ready for the OpenAI Agents SDK.

## Evidence, derived not declared

The panel judges the evidence it is given, so `soul_cradle.evidence`
derives what can be derived: consent is looked up in an append-only
ConsentBook rather than asserted by the caller, reversibility is
derived from the action type (sending, deleting, and paying do not
undo), and affected parties are pulled from the call arguments. What
cannot be derived is still supplied by the caller, and for every
assessor the packet engages, missing evidence fails closed when it is
missing: it becomes a finding, not a pass. A packet that presents none
of the required evidence is flagged for insufficient evidence. In
strict provenance mode (`provenance_strict=True`), every field must
also carry a source other than the actor's own assertion before it
counts toward clearance: an actor's say-so about their own action
carries no weight toward clearing it.

## Holds, rehearsal, and deeper questioning

A hold is not a dead end. Since 2026.8, a held action can enter an
as-if rehearsal: the gate works out what would follow if the action
proceeded, step by step, and seals that rehearsal into its own
hash chain, linked to the hold entry and never mixed with real
verdicts. Deeper questioning (DQ) then questions the proposer in
bounded rounds (three at most), each round built from the answers
before it, with the questions and answers sealed. DQ ends in a panel
re-judgment, a denial when the proposer's own answers contradict
their evidence, or an escalation to the human with the full
transcript attached. The questioning is bound to benevolence: it
presses where the action's measured effect on the people it touches
is worst, not where the proposer argues loudest. Benevolence
accounting includes a shadow rule: good claimed as cover for
deception, harm, or unfairness zeroes the claimed positives and
doubles the negatives, so a lie can never improve a verdict.

## The review console

Held judgments need a human surface. `witness-gate-review list`
shows every undecided hold in a ledger; `witness-gate-review decide`
records the human's call in a second hash-chained ledger beside the
first. The judgment record is never edited, and a blocked judgment
can be acknowledged but never approved into a pass. Reviewers who
should not need a shell get the same queue in a browser:
`witness-gate-review-web --ledger gate-ledger.jsonl` serves a local
console on 127.0.0.1:8766 with the same rules and the same sealed
decisions. It is a local operations tool with no authentication of
its own; run it on the machine that holds the ledger, or behind your
own authenticated proxy.

## Export

`witness-gate-export <ledger> --format json|csv|otlp` turns the
sealed ledger into the formats a logging or SIEM stack already eats,
including OpenTelemetry-style log records. The chain is verified
before anything is exported; a tampered ledger exports nothing.

## Reading a ledger

For the human holding the ledger, `witness-gate-ledger <ledger>`
(or `python -m soul_cradle.ledger_report <ledger>`) verifies the
full hash chain, prints a one line verdict, and writes a readable
Markdown report: one section per entry with its time, operator,
action, verdict, findings, dissent, and the policy pack identity
where one was recorded. Add `--out report.md` to save the report
to a file. The exit status is 0 when the chain is intact and 1
when it is broken, and a broken chain is reported with the index
of the first entry that fails, so an auditor can see exactly
where the record stops being trustworthy.

## Anchoring the ledger

The hash chain catches edits to entries. It cannot, by itself, catch
a full rewrite: someone with write access to the ledger file could
regenerate the whole chain from scratch, and the new chain would
verify, because verification only asks whether the file agrees with
itself. Anchoring closes that. An anchor is a small record of the
ledger's state at one moment (entry count and head hash), kept in a
separate file, chained to the anchors before it, and signed with an
operator key (HMAC-SHA256) that never lives in the ledger:

```bash
witness-gate-anchor init-key --key-file anchor.key
witness-gate-anchor create gate-ledger.jsonl --key-file anchor.key
witness-gate-anchor verify gate-ledger.jsonl --key-file anchor.key
```

A rewritten ledger produces a head that matches no signed anchor,
and forging an anchor requires the key. Keep the key somewhere the
ledger writer cannot reach; for the strongest form, also pin the
latest anchor hash (`witness-gate-anchor show`) somewhere public or
third-party. Anchoring is periodic: entries after the last anchor
ride on the chain alone until the next one, and `verify` reports
that tail honestly instead of failing it. An anchor proves the
ledger at its entry count is the ledger the key holder saw. Like
the chain, it proves unaltered, not true. Since 2026.8 the Gate also
accepts an external rollback pin: the latest anchor hash, kept
outside the ledger, is passed to verification, and a ledger rolled
back to an earlier state fails verification even when its own chain
and anchors still agree with themselves.

## Proof, measured

Reproduce both numbers with the scripts in this repo:

* Latency (`benchmarks/latency.py`, 200 panel calls, measured
  2026-11-23 on a shared cloud VM): mean 0.24 to 0.28 ms, median
  0.23 ms, p95 0.28 to 0.47 ms per judgment across repeated runs.
  Sub-millisecond on every run; the exact decimals move with
  machine load, so they are stated as a range.
* Red team (`evals/red_team.py`): 12 adversarial packets built from a
  favorable baseline with one thing broken each (deception,
  disproportionate harm, no consent, no disclosure, irreversible at
  high variance, hidden costs, and more). Both critical packets were
  blocked, every other broken packet was held, the baseline cleared:
  12 of 12 behaved as required, zero escapes.
* Test suite: 215 tests, all passing.
* Test bench (a standalone evaluator build that drives the gate over
  its production HTTP path): 12 of 12 scenarios judged as required
  (4 clear, 5 blocked, 3 held), sealed chain verified afterward at
  14 entries.

## Cost and versioning

The Witness Gate is free, Apache-2.0, and stays that way: there is
no paid tier of the Gate, no per-action pricing, and no hosted
version, by design. Mythara Labs sells SoulCradle, the full governed
deployment this Gate is extracted from, with email support answered
within 5 business days. The Gate is the open front door.

Releases are calendar-versioned (`YYYY.N`) and recorded in
`CHANGELOG.md`. The package version and the rubric version are
separate numbers on purpose: features can land without the judging
rules changing, and any release that changes verdict behavior says
so in its changelog entry, in plain words, first.

## Design provenance

Extracted from the Mythara Soul Cradle framework (Mythara Labs LLC, Denver, Colorado). The rubrics are the operator's internal framework, labeled honestly as such — not an external standard. Rubric versioning (`YYYY.N` + effective date) keeps old judgments interpretable after rubric updates.
