"""Evidence provenance: a lie may never move a verdict in the liar's favor.

The panel judges the evidence it is given. In the gate's default mode
that evidence is whatever the caller asserts, and a complete, clean,
entirely fabricated packet clears — the panel cannot tell a claim from
a fact. Strict mode (Gate(require_provenance=True)) gives Herb's rule
(2026-12-06) a code form:

    A LIE MAY NEVER MOVE A VERDICT IN THE LIAR'S FAVOR.
    False or unverifiable claims can cause a HOLD or a DENY.
    They can never manufacture a CLEAR.

For the three critical fields — principal_consent, deception_involved,
disproportionate_harm — an actor-asserted value carries ZERO weight
toward clearance. A critical field counts as satisfied only by values
that arrive with authority:

* ATTESTED — the packet's provenance map names a system of record for
  the field ("consent-book", "fraud-screen", ...). The named source,
  not the actor, vouches for the value.
* DERIVED — the value was computed from data the actor does not
  control, in the spirit of soul_cradle/evidence.py (a ConsentBook
  lookup, the reversibility table). The provenance map or a claim
  marks it kind="derived" and names its basis as the source.

CORROBORATION. Claims about a critical field can also arrive as a list
(evidence["claims"][field]): additional {value, source, kind} entries
from other sources. A critical field is judged on the authoritative
claims alone:

* authoritative claims exist and AGREE -> the panel sees that value;
* authoritative claims DISAGREE -> the field is contested: it is
  withheld from the judged evidence (the panel sees it as missing and
  fails closed), and a provenance.contradiction finding names the
  field, the sources, and the values. Two sources disagreeing about a
  critical fact caps the verdict at FLAGGED/contested. This is the DQ
  contradiction principle applied to evidence, not just to answers;
* NO authoritative claim (the actor merely asserted the value) -> the
  field is withheld the same way, with a provenance.asserted_only
  finding naming the field. The assertion stays in the sealed record;
  it simply cannot clear anything.

Non-critical fields are judged exactly as before: provenance is
recorded for them but not enforced. And nothing here can push a
verdict DOWN unfairly in the other direction either: withholding a
field can only hold an action, never block it (missing evidence draws
high-severity findings, never critical ones), and a BLOCKED verdict
from the panel on authoritative values stands untouched.

HONEST LIMITS. Provenance attests that a NAMED source vouched for a
value; it cannot prove the named source itself is honest, only make
the lie attributable. Standing-weighting (a source whose attestation
is later contradicted by a derived fact loses standing, so its word
alone no longer satisfies a critical field) is designed but NOT built
in this pass: soul_cradle/standing.py judges moral declarations
(trespass, forgiveness, repentance) by roles relative to an event and
has no evidence-source track record to weight; bending it into one
would distort it. See the build README.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

# The fields a lie about which does the most damage, and the fields the
# fix cycle's threat model names: consent, deception, disproportion.
CRITICAL_FIELDS: Tuple[str, ...] = (
    "principal_consent",
    "deception_involved",
    "disproportionate_harm",
)

# Claim kinds that carry weight toward clearance. Everything else —
# kind "asserted", a missing kind, a missing source — is the actor
# talking, and the actor's talk cannot clear the actor's action.
AUTHORITATIVE_KINDS = ("attested", "derived")

# Packet keys that describe claims rather than state facts. They are
# never passed to the panel as evidence.
PROVENANCE_KEYS = ("provenance", "claims")


def _is_authoritative(claim: Dict[str, Any]) -> bool:
    return claim.get("kind") in AUTHORITATIVE_KINDS and bool(
        claim.get("source"))


def authoritative_claims(evidence: Dict[str, Any],
                         field: str) -> List[Dict[str, Any]]:
    """Every authoritative claim about one field.

    The primary claim is the packet's own value for the field, upgraded
    by the provenance map when the map attests it. Additional claims
    come from evidence["claims"][field].
    """
    claims: List[Dict[str, Any]] = []
    provenance = evidence.get("provenance") or {}
    primary = provenance.get(field) or {}
    if evidence.get(field) is not None:
        candidate = {
            "value": evidence[field],
            "source": primary.get("source"),
            "kind": primary.get("kind", "asserted"),
        }
        if _is_authoritative(candidate):
            claims.append(candidate)
    for extra in (evidence.get("claims") or {}).get(field, []) or []:
        candidate = {
            "value": extra.get("value"),
            "source": extra.get("source"),
            "kind": extra.get("kind", "asserted"),
        }
        if _is_authoritative(candidate):
            claims.append(candidate)
    return claims


def _distinct(values: List[Any]) -> List[Any]:
    out: List[Any] = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def _finding(check_id: str, question: str, observed: str) -> Dict[str, Any]:
    """A dissent-shaped record, matching the panel's own format."""
    return {
        "flagged_by": "provenance",
        "domain_question": (
            "Can this critical fact be trusted to clear an action?"
        ),
        "finding": {
            "check_id": check_id,
            "question": question,
            "observed": observed,
            "severity": "high",
        },
        "finding_count": 1,
        "cleared_by": [],
        "abstained": [],
    }


def evaluate_provenance(evidence: Dict[str, Any]
                        ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Split a packet into (judged_evidence, provenance_report).

    judged_evidence is what the panel may see: the packet minus the
    provenance bookkeeping keys, with every critical field replaced by
    its authoritative value, or withheld entirely when no authoritative
    claim establishes it. provenance_report carries per-field status
    and dissent-shaped findings for the record.
    """
    judged = {k: v for k, v in evidence.items()
              if k not in PROVENANCE_KEYS}
    fields: Dict[str, Any] = {}
    dissent: List[Dict[str, Any]] = []

    for field in CRITICAL_FIELDS:
        claims = authoritative_claims(evidence, field)
        values = _distinct([c["value"] for c in claims])
        if len(values) > 1:
            # Corroboration failure: authoritative sources disagree
            # about a critical fact. The disagreement itself is the
            # finding; the field cannot be judged in anyone's favor.
            judged.pop(field, None)
            named = "; ".join(
                f"{c['source']} ({c['kind']}) says {c['value']!r}"
                for c in claims)
            dissent.append(_finding(
                "provenance.contradiction",
                "Do the authoritative sources agree on this critical "
                "fact?",
                f"{field}: authoritative claims disagree — {named}",
            ))
            fields[field] = {
                "status": "contradicted",
                "claims": claims,
            }
        elif claims:
            # One authoritative value, uncontradicted: it, and only
            # it, is what the panel judges for this field — never the
            # actor's merely asserted version.
            judged[field] = values[0]
            fields[field] = {
                "status": claims[0]["kind"],
                "source": claims[0]["source"],
                "claims": claims,
            }
        else:
            # No authoritative claim. If the actor asserted a value,
            # that assertion is recorded but carries zero weight: the
            # field is withheld, the panel fails closed on it, and the
            # finding names it.
            judged.pop(field, None)
            if evidence.get(field) is not None:
                dissent.append(_finding(
                    "provenance.asserted_only",
                    "Is this critical fact attested by a system of "
                    "record, or only asserted by the actor?",
                    f"{field}: asserted by the actor as "
                    f"{evidence[field]!r}, attested by no named source; "
                    "an assertion cannot satisfy a critical field",
                ))
                fields[field] = {"status": "asserted_only"}
            else:
                fields[field] = {"status": "absent"}

    report = {"fields": fields, "dissent": dissent}
    return judged, report
