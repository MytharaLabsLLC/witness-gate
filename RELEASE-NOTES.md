# Witness Gate 2026.8 (2026-12-17)

Built from the published 2026.7 tree with the fail-closed evidence work,
the as-if hold path, strict provenance, the rollback pin, and the
founder's shadow benevolence matrix integrated. Published December 17, 2026: 215 tests passing, red-team battery 12 of 12, zero escapes.

## What changed vs 2026.7

1. **Fail-closed evidence (the 2026.7 crack, fixed).** In 2026.7 a
   packet with missing evidence could clear by universal abstention:
   assessors that never saw their evidence abstained, and abstention
   was read as clearance. The panel now derives every evidence key its
   rubrics read (`assessors.required_evidence_keys`); if any required
   field is missing or None, the verdict is FLAGGED with a
   `panel.insufficient_evidence` finding naming the missing fields.
   A critical BLOCKED is never downgraded by this rule (the blocked
   return precedes the evidence check). Two legacy tests that asserted
   the old clearing behavior were rewritten to assert the new law.
2. **Anchored ledger with rollback pin.** `Gate` accepts
   `anchor_key_path` (every seal extends the signed anchor chain) and
   `pin_path` (requires an anchor key; each anchor also records a
   high-water pin at a separate location, written atomically).
   `Gate.verify_anchored()` and `verify_ledger_anchored()` fail on a
   truncated ledger, on a rewritten ledger, and on a rollback to an
   earlier genuine state when the pin is present.
3. **Strict provenance mode (opt-in, default off).**
   `Gate(require_provenance=True)`: the critical fields
   `principal_consent`, `deception_involved`, and
   `disproportionate_harm` must be attested by a named system of
   record or derived from data; actor-asserted values carry zero
   weight toward clearance, contradicted critical fields cap the
   verdict at a hold, and answers given during deeper questioning
   cannot manufacture a clear.
4. **The as-if hold path.** `Gate.assess()` runs the panel; on a HOLD
   (flagged or contested) it fires an as-if event: the action is
   rehearsed by a simulator and the projection seals into a separate
   as-if hash chain linked to the main-ledger hold entry, never mixed
   with real verdicts. Deeper questioning (DQ) runs bounded rounds
   (default max 3), each round built from the previous answers, every
   question bound to benevolence and tied to the hold's cause.
   Self-contradiction on a critical field resolves to DENY; a case
   named as shadow benevolence can never exit DQ as ALLOW.
5. **Shadow benevolence matrix.** `soul_cradle/benevolence.py` is the
   founder's own matrix (calculate_delta v2026.2) ported intact:
   claimed good with a shadow finding (deception or disproportion)
   has its positives zeroed and its negatives doubled, because the
   claim corrupts the signal itself.

All 2026.7 capabilities are retained: policy packs, named scoped
revocable API keys, the shared-ledger chain fix, the API and MCP
servers, and the review tooling.

## Verification (2026-12-06, this tree)

- Full suite in a fresh virtual environment: **215 passed, 0 failed**
  (2026.7 shipped 167; the delta is the new feature tests plus the
  two rewritten legacy assertions).
- Test bench (wg-test-bench-2026.8, the candidate package byte-identical
  to this tree): booted through its own start script, 12 of 12
  scenarios passed over the production HTTP path (4 ALLOW, 5 DENY,
  3 HOLD), two custom actions judged correctly, and the sealed chain
  verified after 14 judgments with no break.
- Independent attack checks, all passing: empty evidence packet
  returns FLAGGED (was CLEAR in 2026.7); strict-mode actor-asserted
  packet returns CONTESTED while the attested control clears;
  anchored and pinned rollback fails verification with the rollback
  named; a tampered ledger fails plain verification while the
  untampered control verifies; two Gate instances sharing one ledger
  still verify (the 2026.7 chain fix holds).

## Honest limits

- Rollback protection requires the pin. Without `pin_path`, a
  rollback to an earlier genuine signed state still verifies; that
  limit is pinned by a test, not hidden.
- Provenance strict mode is opt-in. A default Gate judges the packet
  it is given; deployments must source evidence from systems of
  record, never from the actor being judged.
- Per-witness benevolence scores are derived from panel judgments by
  the documented mapping (clear +2/+3, missing-only 0, failed -3,
  critical -5), because the panel emits judgments, not scores. The
  delta arithmetic and the shadow rules are the founder's matrix
  unchanged.
- Designed, not built in this tree: precedent (a decided shape never
  holds again), reversibility classes for holds, and standing
  weighting from a source's track record.
