"""Plug-and-play wiring for the Witness Gate.

The panel in assessors.py is the judgment core, but using it raw means
every integrator re-implements the same pattern by hand: build an
evidence packet, call the panel before the action runs, enforce the
verdict, and write the judgment somewhere tamper-evident.

This module is that pattern, written once:

    from soul_cradle.plug import Gate

    gate = Gate(operator="billing-service", ledger_path="gate-ledger.jsonl")

    @gate.action(evidence=lambda to, amount: {
        "principal_consent": True,
        "fully_disclosed": True,
        "reversible": amount < 500,
        "deception_involved": False,
    })
    def issue_refund(to, amount):
        ...

    issue_refund(to="customer-9", amount=120)   # judged first, then run

Enforcement, exactly as the panel defines it:

- "clear"     -> the action runs.
- "flagged"   -> the action does NOT run. HeldForReview is raised,
                 unless an on_hold callback is installed; the callback
                 is the human decision point and only its explicit True
                 lets the action run.
- "contested" -> same as flagged. The dissent is in the result.
- "blocked"   -> the action never runs. BlockedByGate is raised.
                 No callback can override a block: one critical witness
                 is enough, and the panel does not outvote it.

Every judgment, clears included, is appended to the ledger when a
ledger_path is configured. The ledger is a hash chain: each entry
carries the hash of the entry before it, so a quietly edited history
fails verify_ledger(). The chain proves the record is unaltered. It
does not prove the record is true.

The chain alone cannot see its own tail being cut off, or the whole
file being regenerated with fresh hashes. For that, configure
anchor_key_path: every seal then also extends the signed anchor chain
(see soul_cradle.anchor), and gate.verify_anchored() checks the ledger
against those anchors. Without an anchor key, behavior is exactly as
before: chain only.

Anchors alone cannot see a rollback: roll the ledger AND the anchors
back together and the pair agrees with itself again. For that,
configure pin_path alongside anchor_key_path: every anchor then also
writes a small pin record (latest anchor hash, anchored entry count,
timestamp) to the pin path, which is expected to live OUTSIDE the
ledger's directory, somewhere the ledger's writer cannot rewrite — a
git commit, a timestamp service, another machine. Anchored
verification checks the pin: a pin that records a later anchored state
than the ledger and anchors present fails verification as a rollback.

Strict mode (require_provenance=True) gives evidence a provenance
rule: for the critical fields (principal_consent, deception_involved,
disproportionate_harm) only values attested by a named system of
record, or derived from data the actor does not control, count toward
clearance; actor-asserted values are recorded but weigh nothing, and
authoritative sources that disagree about a critical fact cap the
verdict at a hold with the disagreement named. A lie may move a
verdict to HOLD or DENY; it may never manufacture a CLEAR. See
soul_cradle.provenance. Default off: behavior exactly as before.

A Gate configured with a simulator and an answerer also gains
assess(): on a hold (flagged or contested), the as-if event fires —
the action is rehearsed into a separate hash-chained as-if ledger and
deeper questioning, bound to benevolence, runs until the hold
resolves, contradicts itself, or escalates. See soul_cradle.asif.

Standard library only, like the rest of the package. Sync and async
functions are both supported.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import os
import time
from typing import Any, Callable, Dict, List, Optional, Union

from .asif import AsIfMixin
from .assessors import (
    PANEL_BLOCKED,
    PANEL_CLEAR,
    PANEL_CONTESTED,
    PANEL_FLAGGED,
    PanelResult,
    panel,
)
from .provenance import evaluate_provenance
from ._files import open_append_private as _open_append_private
from .policy import PolicyError, PolicyPack, load_policy

EvidenceSource = Union[Dict[str, Any], Callable[..., Dict[str, Any]], None]


class GateBlocked(Exception):
    """A critical witness finding refused the action. It did not run."""

    def __init__(self, result: PanelResult, description: str):
        self.result = result
        self.description = description
        super().__init__(f"BLOCKED: {description} — {result.note}")


class HeldForReview(Exception):
    """The panel flagged or contested the action. It did not run.

    A human decides. Install an on_hold callback on the Gate to make
    that decision in code; without one, this exception is the hold.
    """

    def __init__(self, result: PanelResult, description: str):
        self.result = result
        self.description = description
        super().__init__(f"HELD ({result.verdict}): {description} — {result.note}")


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, default=str).encode()


class Gate(AsIfMixin):
    """A gate instance: one operator, one ledger, one hold policy."""

    def __init__(
        self,
        operator: str = "operator",
        ledger_path: Optional[str] = None,
        on_hold: Optional[Callable[[PanelResult, str], bool]] = None,
        default_evidence: Optional[Dict[str, Any]] = None,
        actor: Optional[str] = None,
        ledger: Optional[str] = None,
        policy: Union[str, Dict[str, Any], PolicyPack, None] = None,
        anchor_key_path: Optional[str] = None,
        pin_path: Optional[str] = None,
        require_provenance: bool = False,
        simulator: Optional[Any] = None,
        answerer: Optional[Any] = None,
        asif_ledger_path: Optional[str] = None,
        max_dq_rounds: int = 3,
        dq_convergence_epsilon: int = 1,
    ):
        self.operator = operator
        self.ledger_path = ledger_path if ledger_path is not None else ledger
        self.on_hold = on_hold
        self.default_evidence = dict(default_evidence or {})
        self.actor = actor
        # Fail closed at configuration time: a pack that cannot load
        # raises PolicyError here, so this gate never judges bare.
        self.policy_pack = load_policy(policy) if policy is not None else None
        # Optional path to an anchor key file (soul_cradle.anchor).
        # When set, every seal also extends the signed anchor chain,
        # and verify_anchored() checks the ledger against it. The key
        # is loaded lazily and never written anywhere by this class.
        self.anchor_key_path = anchor_key_path
        self._anchor_key: Optional[bytes] = None
        # Rollback pin (see the module docstring): meaningless without
        # anchors, so it is refused without an anchor key rather than
        # silently providing no protection.
        if pin_path and not anchor_key_path:
            raise ValueError(
                "pin_path requires anchor_key_path: a pin records "
                "anchor state, and there are no anchors without a key")
        self.pin_path = pin_path
        # Strict provenance mode (soul_cradle.provenance). Default off.
        self.require_provenance = require_provenance
        # The hold path (soul_cradle.asif): assess() uses these when a
        # check holds. asif_ledger_path defaults to a sibling file.
        self.simulator = simulator
        self.answerer = answerer
        self.asif_ledger_path = asif_ledger_path or (
            self.ledger_path + ".asif.jsonl" if self.ledger_path else None)
        self.max_dq_rounds = max_dq_rounds
        self.dq_convergence_epsilon = dq_convergence_epsilon
        self._last_hash = self._ledger_tail_hash()

    # -- judgment ------------------------------------------------------

    def _merged(self, evidence: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """The full packet a judgment runs on: defaults, then the
        caller's evidence, then the gate's actor when unset."""
        merged = dict(self.default_evidence)
        merged.update(evidence or {})
        if self.actor and "actor" not in merged:
            merged["actor"] = self.actor
        return merged

    def _judge(self, description: str,
               evidence: Dict[str, Any]) -> PanelResult:
        """Run the panel over a packet, without sealing.

        In strict mode the packet first goes through the provenance
        transform (soul_cradle.provenance.evaluate_provenance): the
        panel judges critical fields on authoritative values only,
        and the provenance findings ride in the result's dissent
        record. As a backstop, a CLEAR that somehow survived with
        provenance findings outstanding is capped at FLAGGED — a lie
        may never move a verdict in the liar's favor. Outside strict
        mode this is exactly panel().
        """
        if not self.require_provenance:
            return panel(description, evidence, policy=self.policy_pack)
        judged, report = evaluate_provenance(evidence)
        result = panel(description, judged, policy=self.policy_pack)
        result.provenance_report = report
        if report["dissent"]:
            result.dissent = list(result.dissent) + report["dissent"]
            if result.verdict == PANEL_CLEAR:
                result = PanelResult(
                    verdict=PANEL_FLAGGED,
                    judgments=result.judgments,
                    dissent=result.dissent,
                    note=(
                        "FLAGGED (provenance cap): authoritative "
                        "evidence does not establish every critical "
                        "field; an actor's assertion cannot clear an "
                        "action. " + result.note
                    ),
                )
                result.provenance_report = report
        return result

    def check(self, description: str, evidence: Dict[str, Any]) -> PanelResult:
        """Judge one proposed action and seal the judgment.

        Judgment only; enforcement lives in the decorator and in
        enforce(). Use this when the action is not a Python call you
        can wrap (an external tool call, a queued job, a workflow step).
        The sealed evidence is the packet as submitted, provenance
        bookkeeping included; the sealed result carries any provenance
        findings that shaped the judgment.
        """
        merged = self._merged(evidence)
        result = self._judge(description, merged)
        self._seal(description, merged, result)
        return result

    def enforce(self, result: PanelResult, description: str) -> None:
        """Apply the verdict. Returns None to proceed; raises to stop."""
        if result.verdict == PANEL_CLEAR:
            return
        if result.verdict == PANEL_BLOCKED:
            raise GateBlocked(result, description)
        # flagged or contested: a human decides
        if self.on_hold is not None and self.on_hold(result, description):
            return
        raise HeldForReview(result, description)

    # -- the decorator --------------------------------------------------

    def action(
        self,
        evidence: EvidenceSource = None,
        describe: Optional[Union[str, Callable[..., str]]] = None,
        action_type: Optional[str] = None,
    ):
        """Wrap a function so the panel judges it before it runs.

        evidence: a dict, or a callable that receives the wrapped
            call's own arguments and returns the evidence dict.
        describe: the action description the witnesses hear. A string,
            a callable receiving the call's arguments, or None for an
            automatic "module.function(args)" description.
        action_type: fills evidence["action_type"] when the evidence
            does not set it.
        """

        def decorator(fn):
            def build_description(args, kwargs):
                if isinstance(describe, str):
                    return describe
                if callable(describe):
                    return describe(*args, **kwargs)
                parts = [repr(a) for a in args]
                parts += [f"{k}={v!r}" for k, v in kwargs.items()]
                joined = ", ".join(parts)
                if len(joined) > 160:
                    joined = joined[:157] + "..."
                return f"{fn.__qualname__}({joined})"

            def build_evidence(args, kwargs):
                ev = dict(evidence(*args, **kwargs)) if callable(evidence) \
                    else dict(evidence or {})
                if action_type and "action_type" not in ev:
                    ev["action_type"] = action_type
                return ev

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapped(*args, **kwargs):
                    description = build_description(args, kwargs)
                    result = self.check(description, build_evidence(args, kwargs))
                    self.enforce(result, description)
                    return await fn(*args, **kwargs)

                return awrapped

            @functools.wraps(fn)
            def wrapped(*args, **kwargs):
                description = build_description(args, kwargs)
                result = self.check(description, build_evidence(args, kwargs))
                self.enforce(result, description)
                return fn(*args, **kwargs)

            return wrapped

        return decorator

    # -- the sealed ledger ----------------------------------------------

    def _ledger_tail_hash(self) -> str:
        """The hash of the ledger's current last entry, read fresh.

        Re-read immediately before every seal: another Gate instance
        (or process) may have appended since this instance was
        constructed, and sealing against a cached tail forks the
        chain into two entries claiming the same parent.
        """
        if not self.ledger_path or not os.path.exists(self.ledger_path):
            return ""
        tail = ""
        with open(self.ledger_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    tail = json.loads(line).get("hash", "")
        return tail

    def _load_anchor_key(self) -> bytes:
        from . import anchor
        if self._anchor_key is None:
            self._anchor_key = anchor.load_key(self.anchor_key_path)
        return self._anchor_key

    def _seal(self, description: str, evidence: Dict[str, Any],
              result: PanelResult) -> None:
        if not self.ledger_path:
            return
        # Never trust the tail cached at construction time; another
        # instance may have sealed since. Read the true chain tail.
        self._last_hash = self._ledger_tail_hash()
        entry = {
            "ts": int(time.time()),
            "operator": self.operator,
            "action": description,
            "evidence": evidence,
            "result": result.to_dict(),
            "prev_hash": self._last_hash,
        }
        if self.policy_pack is not None:
            # The pack identity is part of the sealed body, added
            # before hashing, so verify_ledger covers it exactly like
            # every other field. Entries sealed without a pack carry
            # no "policy" key and verify as they always have.
            entry["policy"] = self.policy_pack.identity()
        entry["hash"] = hashlib.sha256(
            self._last_hash.encode() + _canonical(entry)
        ).hexdigest()
        with _open_append_private(self.ledger_path) as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
        self._last_hash = entry["hash"]
        if self.anchor_key_path:
            # Extend the signed anchor chain to cover this entry, so
            # truncation or a full rewrite of the ledger fails
            # verify_anchored(). create_anchor refuses (loudly) if
            # the chain or the existing anchors do not verify; that
            # AnchorError propagates rather than sealing unanchored
            # under a configuration that promised anchoring.
            from . import anchor
            record = anchor.create_anchor(self.ledger_path,
                                          self._load_anchor_key())
            if self.pin_path:
                self._write_pin(record)

    # -- the rollback pin -------------------------------------------------

    def _write_pin(self, anchor_record: Dict[str, Any]) -> None:
        """Record the latest anchored state at the pin path.

        The pin is a high-water mark kept OUTSIDE the ledger's own
        files: latest anchor hash, anchored entry count, ledger head,
        timestamp. It is written after every anchor, atomically
        (temp file + rename), and it is only as strong as its location
        — see _pin_failures and the build README for the honest limit.
        """
        pin = {
            "version": 1,
            "ledger": os.path.basename(self.ledger_path or ""),
            "entries": anchor_record["entries"],
            "head": anchor_record["head"],
            "anchor_hash": anchor_record["anchor_hash"],
            "ts": int(time.time()),
        }
        directory = os.path.dirname(os.path.abspath(self.pin_path))
        os.makedirs(directory, exist_ok=True)
        tmp_path = self.pin_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(pin, sort_keys=True) + "\n")
        os.replace(tmp_path, self.pin_path)

    def verify_anchored(self):
        """Check this gate's ledger against its signed anchors.

        Returns (ok, details) from soul_cradle.anchor.verify_anchors,
        extended with the rollback-pin check when pin_path is
        configured. ok is False when the ledger was truncated,
        rewritten, or the anchors were forged, even when the bare hash
        chain still verifies — and, with a pin, when the ledger and
        anchors were rolled back together to an earlier state the pin
        remembers passing. Requires ledger_path and anchor_key_path.
        """
        if not self.ledger_path:
            raise ValueError("verify_anchored: no ledger configured")
        if not self.anchor_key_path:
            raise ValueError(
                "verify_anchored: no anchor key configured for this gate")
        from . import anchor
        ok, details = anchor.verify_anchors(self.ledger_path,
                                            self._load_anchor_key())
        if self.pin_path:
            failures = _pin_failures(self.ledger_path, self.pin_path,
                                     details)
            details["failures"].extend(failures)
            details["ok"] = not details["failures"]
            ok = details["ok"]
        return ok, details


def _pin_failures(ledger_path: str, pin_path: str,
                  details: Dict[str, Any]) -> List[str]:
    """Compare the pin's high-water mark against the anchors present.

    The pin remembers the latest anchored state the gate actually
    sealed. If the anchors present end EARLIER than the pin — fewer
    anchored entries, or the pin's anchor is not among them — then
    history was rolled back after the pin was written, and the
    rollback is named. A pin BEHIND the anchors (anchors advanced
    after the last pin write) is reported as pin_stale in details,
    not a failure: the pin accuses only in one direction, the
    direction an attacker needs.
    """
    from . import anchor
    if not os.path.exists(pin_path):
        return [
            "pin file missing: a pin was configured but none exists "
            "at the pin path; the high-water mark is gone"
        ]
    try:
        with open(pin_path, "r", encoding="utf-8") as fh:
            pin = json.load(fh)
        pin_entries = int(pin["entries"])
        pin_hash = str(pin["anchor_hash"])
    except Exception as exc:
        return [f"pin file unreadable ({exc}); cannot rule out rollback"]
    details["pin"] = {"entries": pin_entries, "anchor_hash": pin_hash}

    anchors = anchor.read_anchors(anchor.anchors_path_for(ledger_path))
    presented_entries = anchors[-1].get("entries", 0) if anchors else 0
    presented_hashes = {a.get("anchor_hash") for a in anchors}
    failures: List[str] = []
    if pin_entries > presented_entries:
        failures.append(
            f"rollback detected: the pin records {pin_entries} "
            f"anchored entries (anchor {pin_hash[:16]}...) but the "
            f"anchors present end at {presented_entries}; the ledger "
            "and its anchors were rolled back to an earlier state "
            "after the pin was written")
    elif pin_hash not in presented_hashes:
        failures.append(
            "rollback detected: the pin's anchor "
            f"({pin_hash[:16]}...) is not among the anchors present; "
            "the anchor chain was replaced after the pin was written")
    elif pin_entries < presented_entries:
        details["pin_stale"] = True
    return failures


def verify_ledger_anchored(ledger_path: str, anchor_key_path: str,
                           pin_path: Optional[str] = None):
    """Verify a ledger against its signed anchors (soul_cradle.anchor).

    Returns (ok, details). Unlike verify_ledger, this also fails when
    the ledger's tail was truncated or the whole file was rewritten
    with recomputed hashes, because the signed anchor recorded the
    entry count and head hash the key holder actually saw. When
    pin_path is given, the rollback pin is checked too: a ledger and
    anchors rolled back together fail, because the pin remembers the
    later anchored state they came from.
    """
    from . import anchor
    ok, details = anchor.verify_anchors(
        ledger_path, anchor.load_key(anchor_key_path))
    if pin_path:
        failures = _pin_failures(ledger_path, pin_path, details)
        details["failures"].extend(failures)
        details["ok"] = not details["failures"]
        ok = details["ok"]
    return ok, details


def _chain_break(entries: List[Dict[str, Any]]) -> Optional[tuple]:
    """Walk parsed entries the way verify_ledger always has.

    Returns (index, reason) for the first entry that breaks the
    chain, or None when the chain is intact. This is the single
    chain computation for the package: verify_ledger and
    verify_ledger_detailed both read their verdict from it, so the
    two can never disagree.
    """
    prev = ""
    for i, entry in enumerate(entries):
        if entry.get("prev_hash") != prev:
            return i, "prev_hash does not match the previous entry's hash"
        claimed = entry.get("hash", "")
        body = {k: v for k, v in entry.items() if k != "hash"}
        actual = hashlib.sha256(prev.encode() + _canonical(body)).hexdigest()
        if actual != claimed:
            return i, "entry hash does not match the entry's contents"
        prev = claimed
    return None


def verify_ledger(ledger_path: str) -> bool:
    """Recompute the hash chain. False means the record was altered."""
    prev = ""
    with open(ledger_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            if entry.get("prev_hash") != prev:
                return False
            claimed = entry.get("hash", "")
            body = {k: v for k, v in entry.items() if k != "hash"}
            actual = hashlib.sha256(prev.encode() + _canonical(body)).hexdigest()
            if actual != claimed:
                return False
            prev = claimed
    return True


def verify_ledger_detailed(ledger_path: str) -> Dict[str, Any]:
    """Verify the chain and say where it breaks.

    Returns a dict: ok (bool), entries (count of entries read),
    break_index (0-based index of the first entry that fails, or
    None), and reason (plain language, empty when ok). A line that
    is not valid JSON counts as a break at that line's index.
    Same chain math as verify_ledger, via _chain_break.
    """
    entries = []
    with open(ledger_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                return {"ok": False, "entries": len(entries),
                        "break_index": len(entries),
                        "reason": "line is not valid JSON"}
    brk = _chain_break(entries)
    if brk is None:
        return {"ok": True, "entries": len(entries),
                "break_index": None, "reason": ""}
    index, reason = brk
    return {"ok": False, "entries": len(entries),
            "break_index": index, "reason": reason}
