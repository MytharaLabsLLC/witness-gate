"""Witness Gate — an accountable-AI trust layer.

A minimal, standalone extract: eight evidence-fed witness assessors
(:mod:`soul_cradle.assessors`), a tamper-evident hash-chained attestation
record (:mod:`soul_cradle.emotional_chain`), and the signed standing
matrix that seals assessor declarations (:mod:`soul_cradle.standing`).

No external dependencies beyond the Python standard library.
"""

from . import assessors, emotional_chain, standing
from .plug import (Gate, GateBlocked, HeldForReview, verify_ledger,
                   verify_ledger_anchored, verify_ledger_detailed)
from .asif import (AsIfLedger, FailingSimulator, Outcome,
                   ScriptedAnswerer, StubSimulator, verify_asif_ledger)
from .policy import PolicyError, PolicyPack, load_policy

__all__ = [
    "assessors", "emotional_chain", "standing",
    "Gate", "GateBlocked", "HeldForReview", "verify_ledger",
    "verify_ledger_anchored", "verify_ledger_detailed",
    "AsIfLedger", "FailingSimulator", "Outcome", "ScriptedAnswerer",
    "StubSimulator", "verify_asif_ledger",
    "PolicyError", "PolicyPack", "load_policy",
]
__version__ = "2026.8"
