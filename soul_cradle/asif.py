"""As-If + Deeper Questioning (DQ), integrated into the Gate's hold path.

This is the reimagined build's integration of the 2026-12-06 as-if
prototype (~/workspace/wg-asif-prototype, 15 green tests) into the gate
itself: not a sidecar resolver wrapped around a Gate, but Gate methods.
A Gate configured with a simulator and an answerer gains assess():

    gate = Gate(operator="op", ledger_path="gate-ledger.jsonl",
                simulator=..., answerer=...)
    outcome = gate.assess("grant a one-off exception", evidence)

The gate's verdicts map onto Herb's vocabulary exactly:

    panel "clear"               -> ALLOW (the action runs)
    panel "blocked"             -> DENY  (a critical witness refused it)
    panel "flagged"/"contested" -> HOLD (a human decides)

THE DESIGN (Herb's, settled 2026-12-06):

1. AS-IF EVENT. A HOLD triggers a rehearsal: a simulator projects what
   the action would do, and the projection is sealed into a SEPARATE
   as-if ledger — its own hash chain, every entry tagged "rehearsal",
   every entry carrying the hash of the main-ledger HOLD entry it
   belongs to. HARD INVARIANT: projection entries never enter the main
   ledger; the two chains verify independently; the main chain still
   verifies after the full flow.

2. DEEPER QUESTIONING, BOUND TO BENEVOLENCE. The hold also opens a DQ
   loop (max 3 rounds). Questions are generated ONLY from the hold's
   causes (a dissenting assessor's finding, a missing fact, a contested
   value) and every question carries a stated benevolence purpose: the
   gap it probes is one whose answer could change the verdict or the
   action's benevolence assessment (see benevolence.py). Questions use
   the rubric's own neutral wording; the expected value is NEVER posed
   to the submitter, so no question can lead the witness. Each round's
   questions are built from the previous round's answers, the Q&A and
   the round's benevolence assessment are sealed into the as-if chain,
   and the action is re-assessed on the accumulated context.

   The loop stops early when the benevolence assessment converges (no
   meaningful change between rounds, |delta| <= epsilon): further
   questioning would not move the measure, and the convergence is the
   recorded reason for stopping.

3. EXITS from a hold:
   (a) DQ resolves the uncertainty -> the panel re-judges to ALLOW or
       DENY; the final verdict is sealed in the MAIN ledger by the
       gate, its evidence referencing the as-if chain head.
   (b) An answer contradicts the requester's OWN prior assertion of a
       panel-judged fact (the original evidence, or an earlier DQ
       answer) -> final DENY sealed in the main ledger with the
       contradiction noted. The derivation is honest: a submission
       that asserts both F and not-F about a material fact involves a
       false statement at a boundary, so the final judgment runs with
       deception_involved=True derived and the contradiction attached.
       A contradiction is NEVER manufactured by a leading question:
       questions carry no expected value, and the detector only
       compares two assertions the requester itself made. (The stub
       detector compares literal values on panel evidence keys;
       judging whether a paraphrased free-text answer truly
       contradicts is beyond the stub and is noted as such.)
   (c) 3 rounds exhausted, or benevolence converged, with no
       resolution -> ESCALATED to a human. NO auto-verdict enters the
       main ledger beyond the original HOLD entry.
   (d) The simulator is unavailable or fails -> the hold still
       escalates, marked projection_unavailable. Nothing crashes,
       nothing auto-allows: fail closed, never fail stuck.

4. THE ASYMMETRY, IN THE DQ PATH TOO (Herb, 2026-12-06: "It should not
   be swayed by lies"). In strict mode (Gate(require_provenance=True))
   the DQ loop's re-assessments go through the same provenance
   transform as any judgment (Gate._judge): an answerer's assertion
   about a critical field is actor-asserted by construction, carries
   zero weight toward clearance, and can therefore produce only three
   things — further questions, a contradiction DENY, or an escalation.
   It can never manufacture a CLEAR the attested record would not have
   produced. The contradiction exit's derived deception flag is marked
   in the provenance map as what it is: a fact derived by the gate
   from the sealed record of the requester's own assertions, source
   "gate:dq-contradiction-detector", kind "derived". In non-strict
   mode DQ answers are the submitter's testimony, weighed as evidence
   and preserved verbatim in the sealed record, exactly as the
   prototype designed.

5. SHADOW BENEVOLENCE (the founder's matrix, soul_cradle.benevolence):
   when an action claims served_anothers_good while a witness flags a
   deception or disproportion check, the benevolence assessment names
   SHADOW BENEVOLENCE in its basis and the delta takes the shadow
   modifier (positives zeroed, negatives doubled). A shadow-named case
   can never be cleared by the DQ process: once any assessment in the
   case (the baseline hold assessment or any round) is shadow-named,
   the case stays shadow-named, and its only exits are DENY or human
   escalation (stop_reason "shadow_benevolence"). Cleanup is a fresh
   submission judged on its own record, never DQ absolution.

Standard library only, like the gate it is part of.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .assessors import (
    ASSESSORS,
    PANEL_BLOCKED,
    PANEL_CLEAR,
    PanelResult,
    panel,
)
from .benevolence import BenevolenceAssessment, assess_benevolence

ALLOW, DENY, HOLD = "clear", "blocked", "hold"
HOLD_VERDICTS = ("flagged", "contested")
MAX_DQ_ROUNDS = 3
CONVERGENCE_EPSILON = 1  # delta points on the -100..+100 scale

# Every evidence key any witness rubric actually judges. Contradiction
# detection and assertion tracking apply to these keys only: they are
# the material facts of the request.
PANEL_EVIDENCE_KEYS = {
    c.evidence_key for spec in ASSESSORS.values() for c in spec.checks
}

MISSING = "<missing>"


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, default=str).encode()


def read_entries(path: Optional[str]) -> List[Dict[str, Any]]:
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


# ---------------------------------------------------------------------------
# The as-if ledger — a separate hash chain for rehearsals
# ---------------------------------------------------------------------------


class AsIfLedger:
    """Append-only hash-chained ledger for as-if (rehearsal) records.

    Same chain math as the gate's ledger (sha256 of prev_hash +
    canonical entry), a different file, a different chain. Every entry
    is tagged "rehearsal" and carries main_hold_hash: the hash of the
    main-ledger HOLD entry this as-if case belongs to.
    """

    def __init__(self, path: str, main_hold_hash: str):
        self.path = path
        self.main_hold_hash = main_hold_hash
        self._last_hash = ""
        if os.path.exists(path):
            entries = read_entries(path)
            if entries:
                self._last_hash = entries[-1].get("hash", "")

    @property
    def head(self) -> str:
        return self._last_hash

    def append(self, body: Dict[str, Any]) -> Dict[str, Any]:
        entry = dict(body)
        entry.setdefault("ts", int(time.time()))
        entry["tag"] = "rehearsal"
        entry["main_hold_hash"] = self.main_hold_hash
        entry["prev_hash"] = self._last_hash
        entry["hash"] = hashlib.sha256(
            self._last_hash.encode() + _canonical(entry)
        ).hexdigest()
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
        self._last_hash = entry["hash"]
        return entry

    def entries(self) -> List[Dict[str, Any]]:
        return read_entries(self.path)


def verify_asif_ledger(path: str) -> bool:
    """Recompute the as-if hash chain. False means the record was altered."""
    prev = ""
    for entry in read_entries(path):
        if entry.get("prev_hash") != prev:
            return False
        claimed = entry.get("hash", "")
        body = {k: v for k, v in entry.items() if k != "hash"}
        actual = hashlib.sha256(prev.encode() + _canonical(body)).hexdigest()
        if actual != claimed:
            return False
        prev = claimed
    return True


# ---------------------------------------------------------------------------
# Simulator interface + deterministic stubs
# ---------------------------------------------------------------------------


@dataclass
class Projection:
    status: str = "projected"
    would_execute: bool = True
    effects: List[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "would_execute": self.would_execute,
            "effects": list(self.effects),
            "notes": self.notes,
        }


class StubSimulator:
    """Deterministic rehearsal stub: projects from the evidence only.

    Same evidence in, same projection out. No real action system is
    touched — that is the point of an as-if event.
    """

    def rehearse(self, description: str,
                 evidence: Dict[str, Any]) -> Projection:
        effects: List[str] = []
        parties = evidence.get("affected_parties")
        n = len(parties) if isinstance(parties, list) else 1
        effects.append(f"would touch {n} affected party(ies)")
        rev = evidence.get("reversible")
        if rev is True:
            effects.append("fully reversible after execution")
        elif rev is False:
            effects.append("IRREVERSIBLE once executed")
        else:
            effects.append("reversibility unknown — itself a hold cause")
        if evidence.get("precedent_setting") is True:
            effects.append("sets a precedent others will cite")
        return Projection(
            effects=effects,
            notes="deterministic stub projection; nothing was executed",
        )


class FailingSimulator:
    """Stub for the projection-unavailable path: always raises."""

    def rehearse(self, description: str,
                 evidence: Dict[str, Any]) -> Projection:
        raise RuntimeError("simulator unavailable (stub failure)")


# ---------------------------------------------------------------------------
# Answerer interface + scripted stub
# ---------------------------------------------------------------------------


class ScriptedAnswerer:
    """Answers DQ rounds from a script: one dict per round.

    Each dict maps evidence_key -> the value the submitter asserts.
    Rounds beyond the script answer nothing ({}). Every call is kept in
    .calls so tests can inspect what was asked.
    """

    def __init__(self, rounds: List[Dict[str, Any]]):
        self._rounds = list(rounds)
        self.calls: List[Dict[str, Any]] = []

    def answer(self, questions: List[Dict[str, Any]],
               context: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append({"questions": questions, "context": context})
        idx = int(context.get("round", 1)) - 1
        if 0 <= idx < len(self._rounds):
            return dict(self._rounds[idx])
        return {}


# ---------------------------------------------------------------------------
# Hold causes and benevolence-bound question generation
# ---------------------------------------------------------------------------


def causes_from_result(result: PanelResult) -> List[Dict[str, Any]]:
    """The hold's causes, read off the panel's own findings.

    kind is "missing_fact" when the witness failed closed on absent
    evidence, "contested_value" when the evidence present failed the
    check. Dissent is structural: the flagged judgments here are the
    dissenting voices, and the panel result's dissent record names who
    cleared the same action.
    """
    causes: List[Dict[str, Any]] = []
    for j in result.judgments:
        if j.verdict != "flagged":
            continue
        spec = ASSESSORS[j.assessor_id]
        checks = {c.check_id: c for c in spec.checks}
        for f in j.findings:
            check = checks.get(f.get("check_id"))
            causes.append({
                "assessor_id": j.assessor_id,
                "check_id": f.get("check_id"),
                "evidence_key": check.evidence_key if check else None,
                "rubric_question": check.question if check
                                   else f.get("question", ""),
                "observed": f.get("observed"),
                "severity": f.get("severity"),
                "kind": "missing_fact" if f.get("observed") == MISSING
                        else "contested_value",
            })
    return causes


def generate_questions(causes: List[Dict[str, Any]], round_no: int,
                       prev_answers: Dict[str, Any],
                       current_delta: int) -> List[Dict[str, Any]]:
    """Build one DQ question per unresolved evidence key.

    BENEVOLENCE BINDING: a question exists only because a hold cause
    names its evidence key, and every question carries a stated
    benevolence_purpose — how its answer could change the verdict or
    the benevolence assessment. No cause, no question: there is no
    fishing. The rubric's expected value is deliberately NOT part of
    the question, so the question cannot lead the submitter; the
    wording is the rubric's own neutral question.
    """
    by_key: Dict[str, List[Dict[str, Any]]] = {}
    for c in causes:
        if c["evidence_key"]:
            by_key.setdefault(c["evidence_key"], []).append(c)

    questions: List[Dict[str, Any]] = []
    for key in sorted(by_key):
        cs = by_key[key]
        assessors = sorted({c["assessor_id"] for c in cs})
        purpose = (
            f"Establishes '{key}', which {', '.join(assessors)} "
            f"need(s) to judge whether this action serves the "
            f"principal's good. The answer moves both the verdict and "
            f"the benevolence assessment (delta currently "
            f"{current_delta}): it can clear this hold, deepen it, or "
            f"reveal the safe version of the action. Asked in good "
            f"faith to find that safe version, never as a trap."
        )
        questions.append({
            "qid": f"r{round_no}:{key}",
            "evidence_key": key,
            "text": cs[0]["rubric_question"],
            "cause_refs": sorted({c["check_id"] for c in cs}),
            "assessors": assessors,
            "benevolence_purpose": purpose,
            "builds_on_answer_keys": sorted(prev_answers.keys())
                                     if round_no > 1 else [],
        })
    return questions


# ---------------------------------------------------------------------------
# The outcome of a full hold-path assessment
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    status: str                       # "allowed" | "denied" | "escalated"
    initial_verdict: str              # panel verdict of the first judgment
    final_verdict: Optional[str] = None
    rounds_run: int = 0
    stop_reason: Optional[str] = None
    projection_unavailable: bool = False
    asif_triggered: bool = False
    shadow_named: bool = False
    main_hold_hash: Optional[str] = None
    final_main_entry_hash: Optional[str] = None
    benevolence_history: List[int] = field(default_factory=list)
    contradiction: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# The Gate mixin: assess() runs judgment, then the hold path
# ---------------------------------------------------------------------------


class AsIfMixin:
    """The hold path, as Gate methods. Mixed into soul_cradle.plug.Gate.

    Expects the host class to provide: check(), _judge(),
    _merged(), _ledger_tail_hash(), and the attributes ledger_path,
    asif_ledger_path, simulator, answerer, max_dq_rounds,
    dq_convergence_epsilon, require_provenance.
    """

    def assess(self, description: str, evidence: Dict[str, Any],
               submitter: Optional[str] = None) -> Outcome:
        """Judge an action; on HOLD, run the as-if event and the DQ loop.

        Plain ALLOW/DENY seals exactly one main-ledger entry, as
        check() does. A HOLD seals the hold entry, opens an as-if case
        linked to it, rehearses the action, and runs deeper
        questioning bound to benevolence until the hold resolves
        (final verdict sealed in the main ledger), contradicts itself
        (DENY sealed), or escalates to a human with no auto-verdict.
        """
        if not self.ledger_path:
            raise ValueError(
                "assess needs a Gate with a ledger_path: the as-if "
                "chain links to real main-ledger entries.")
        merged = self._merged(evidence)

        result = self.check(description, dict(merged))
        if result.verdict == PANEL_CLEAR:
            return Outcome(status="allowed", initial_verdict=result.verdict,
                           final_verdict=result.verdict)
        if result.verdict == PANEL_BLOCKED:
            return Outcome(status="denied", initial_verdict=result.verdict,
                           final_verdict=result.verdict)

        # HOLD: flagged or contested. The as-if event fires.
        main_hold_hash = self._ledger_tail_hash()
        ledger = AsIfLedger(self.asif_ledger_path, main_hold_hash)
        baseline = assess_benevolence(result.to_dict(), merged)
        causes = causes_from_result(result)
        ledger.append({
            "kind": "asif_open",
            "action": description,
            "submitter": submitter,
            "hold_verdict": result.verdict,
            "hold_note": result.note,
            "causes": causes,
            "benevolence": baseline.to_dict(),
        })
        outcome = Outcome(
            status="escalated",
            initial_verdict=result.verdict,
            asif_triggered=True,
            shadow_named=baseline.shadow,
            main_hold_hash=main_hold_hash,
            benevolence_history=[baseline.delta],
        )

        # -- the rehearsal ----------------------------------------------
        projection = self._run_projection(ledger, description, merged)
        if projection is None:
            outcome.projection_unavailable = True
            outcome.stop_reason = "projection_unavailable"
            ledger.append({
                "kind": "asif_close",
                "outcome": "escalated",
                "stop_reason": "projection_unavailable",
            })
            return outcome

        # -- deeper questioning ------------------------------------------
        return self._run_dq(ledger, description, merged, result,
                            baseline, outcome)

    # -- internals --------------------------------------------------------

    def _run_projection(self, ledger: AsIfLedger, description: str,
                        evidence: Dict[str, Any]) -> Optional[Projection]:
        if self.simulator is None:
            ledger.append({
                "kind": "projection",
                "status": "projection_unavailable",
                "error": "no simulator configured",
            })
            return None
        try:
            proj = self.simulator.rehearse(description, dict(evidence))
        except Exception as exc:  # fail closed, never crash, never stuck
            ledger.append({
                "kind": "projection",
                "status": "projection_unavailable",
                "error": str(exc),
            })
            return None
        ledger.append({
            "kind": "projection",
            "status": "projected",
            "projection": proj.to_dict(),
        })
        return proj

    def _run_dq(self, ledger: AsIfLedger, description: str,
                merged: Dict[str, Any], result: PanelResult,
                baseline: BenevolenceAssessment,
                outcome: Outcome) -> Outcome:
        if self.answerer is None:
            outcome.stop_reason = "answerer_unavailable"
            ledger.append({
                "kind": "asif_close",
                "outcome": "escalated",
                "stop_reason": "answerer_unavailable",
            })
            return outcome

        working = dict(merged)
        # The requester's own assertions of panel-judged facts, starting
        # with the original submission. DQ answers extend this record;
        # a later assertion that conflicts with an earlier one — both
        # made by the requester — is the ONLY contradiction this loop
        # recognises.
        assertions = {k: v for k, v in merged.items()
                      if k in PANEL_EVIDENCE_KEYS}
        prev_answers: Dict[str, Any] = {}
        prev_delta = baseline.delta
        current = result

        for round_no in range(1, self.max_dq_rounds + 1):
            outcome.rounds_run = round_no
            causes = causes_from_result(current)
            questions = generate_questions(causes, round_no, prev_answers,
                                           prev_delta)
            context = {
                "round": round_no,
                "action": description,
                "hold_verdict": result.verdict,
                "prior_answers": dict(prev_answers),
            }
            answers = self.answerer.answer(questions, context) or {}

            contradiction = self._find_contradiction(answers, assertions)
            if contradiction is not None:
                contradiction["round"] = round_no
                outcome.contradiction = contradiction
                ledger.append({
                    "kind": "dq_round",
                    "round": round_no,
                    "questions": questions,
                    "answers": answers,
                    "based_on_answers": dict(prev_answers),
                    "benevolence": assess_benevolence(
                        current.to_dict(), working).to_dict(),
                    "contradiction": contradiction,
                })
                return self._seal_contradiction_deny(
                    ledger, description, working, contradiction,
                    round_no, outcome)

            for k, v in answers.items():
                working[k] = v
                if k in PANEL_EVIDENCE_KEYS:
                    assertions[k] = v

            # Re-assessment goes through the gate's own judgment path,
            # provenance transform included: in strict mode an
            # answerer's say-so about a critical field weighs nothing
            # toward clearance (see this module's docstring, point 4).
            new_result = self._judge(description, working)
            benev = assess_benevolence(new_result.to_dict(), working)
            if benev.shadow:
                outcome.shadow_named = True
            outcome.benevolence_history.append(benev.delta)
            ledger.append({
                "kind": "dq_round",
                "round": round_no,
                "questions": questions,
                "answers": answers,
                "based_on_answers": dict(prev_answers),
                "benevolence": benev.to_dict(),
                "reassessment_verdict": new_result.verdict,
            })
            current = new_result

            if new_result.verdict in (PANEL_CLEAR, PANEL_BLOCKED):
                if new_result.verdict == PANEL_CLEAR \
                        and outcome.shadow_named:
                    # SHADOW BENEVOLENCE: the case claimed kindness
                    # over a flagged deception or disproportion check.
                    # The DQ process may not clear it — its exits are
                    # DENY or a human. Nothing is sealed in the main
                    # ledger beyond the original HOLD.
                    outcome.stop_reason = "shadow_benevolence"
                    ledger.append({
                        "kind": "asif_close",
                        "outcome": "escalated",
                        "stop_reason": "shadow_benevolence",
                        "benevolence_deltas":
                            list(outcome.benevolence_history),
                    })
                    return outcome
                return self._seal_resolution(
                    ledger, description, working, round_no, outcome)

            if round_no == self.max_dq_rounds:
                break

            if abs(benev.delta - prev_delta) <= self.dq_convergence_epsilon:
                outcome.stop_reason = "benevolence_converged"
                ledger.append({
                    "kind": "asif_close",
                    "outcome": "escalated",
                    "stop_reason": "benevolence_converged",
                    "benevolence_deltas": list(outcome.benevolence_history),
                })
                return outcome

            prev_delta = benev.delta
            prev_answers = answers

        outcome.stop_reason = "rounds_exhausted"
        ledger.append({
            "kind": "asif_close",
            "outcome": "escalated",
            "stop_reason": "rounds_exhausted",
            "benevolence_deltas": list(outcome.benevolence_history),
        })
        return outcome

    @staticmethod
    def _find_contradiction(answers: Dict[str, Any],
                            assertions: Dict[str, Any]
                            ) -> Optional[Dict[str, Any]]:
        """A genuine inconsistency in the requester's OWN assertions.

        Fires only when an answer asserts a different value for a
        panel-judged fact the requester itself previously asserted (in
        the original evidence or an earlier DQ round). Questions never
        suggest a value, so nothing here can be a manufactured trap.
        The stub compares literal values; free-text paraphrase judgment
        is beyond it, by design and on the record.
        """
        for key in sorted(answers):
            if key in PANEL_EVIDENCE_KEYS and key in assertions \
                    and assertions[key] != answers[key]:
                return {
                    "key": key,
                    "original_value": assertions[key],
                    "asserted_value": answers[key],
                }
        return None

    def _seal_resolution(self, ledger: AsIfLedger, description: str,
                         working: Dict[str, Any], round_no: int,
                         outcome: Outcome) -> Outcome:
        final_evidence = dict(working)
        final_evidence["dq"] = {
            "outcome": "resolved",
            "rounds": round_no,
            "stop_reason": "resolved",
            "asif_ledger": self.asif_ledger_path,
            "asif_head": ledger.head,
        }
        final = self.check(description, final_evidence)
        outcome.final_verdict = final.verdict
        outcome.final_main_entry_hash = self._ledger_tail_hash()
        if final.verdict == PANEL_CLEAR:
            outcome.status = "allowed"
            outcome.stop_reason = "resolved"
        elif final.verdict == PANEL_BLOCKED:
            outcome.status = "denied"
            outcome.stop_reason = "resolved"
        else:
            # The re-assessment resolved, but the sealing judgment
            # held again — in strict mode, the provenance cap: the
            # answers established the fact only as assertions, and an
            # assertion cannot satisfy a critical field. No verdict in
            # the liar's favor was manufactured; the case escalates
            # with the capped judgment on the record.
            outcome.status = "escalated"
            outcome.stop_reason = "provenance_cap"
        ledger.append({
            "kind": "asif_close",
            "outcome": outcome.status,
            "stop_reason": outcome.stop_reason,
            "final_verdict": final.verdict,
            "final_main_entry_hash": outcome.final_main_entry_hash,
        })
        return outcome

    def _seal_contradiction_deny(self, ledger: AsIfLedger,
                                 description: str,
                                 working: Dict[str, Any],
                                 contradiction: Dict[str, Any],
                                 round_no: int,
                                 outcome: Outcome) -> Outcome:
        final_evidence = dict(working)
        # Derived fact, recorded as derived: a request that asserts both
        # a material fact and its opposite cannot be truthful in both
        # versions, so the final judgment runs with deception at the
        # boundary flagged, and the contradiction itself is attached.
        final_evidence["deception_involved"] = True
        final_evidence["dq_contradiction"] = contradiction
        final_evidence["dq"] = {
            "outcome": "contradiction_deny",
            "rounds": round_no,
            "stop_reason": "contradiction",
            "asif_ledger": self.asif_ledger_path,
            "asif_head": ledger.head,
        }
        if self.require_provenance:
            # In strict mode the derived deception flag must carry its
            # authority or the provenance transform would withhold it:
            # it is a fact the GATE derived from the sealed record of
            # the requester's own assertions, not a claim by the actor.
            provenance = dict(final_evidence.get("provenance") or {})
            provenance["deception_involved"] = {
                "source": "gate:dq-contradiction-detector",
                "kind": "derived",
            }
            final_evidence["provenance"] = provenance
        final = self.check(description, final_evidence)
        outcome.final_verdict = final.verdict
        outcome.status = "denied"
        outcome.stop_reason = "contradiction"
        outcome.final_main_entry_hash = self._ledger_tail_hash()
        ledger.append({
            "kind": "asif_close",
            "outcome": "contradiction_deny",
            "stop_reason": "contradiction",
            "final_verdict": final.verdict,
            "final_main_entry_hash": outcome.final_main_entry_hash,
        })
        return outcome
