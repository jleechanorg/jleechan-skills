"""Fixture-first parsing of replies for already verified decision cards.

The caller must authenticate owner and route separately. Prefix-only messages,
implicit affirmations and unknown targets cannot produce queue requests here.
No transport, credential lookup or external execution is registered.
"""

import re


_EXPLICIT = re.compile(r"DECISION ([0-9a-f]{64}) ([1-9][0-9]{0,14}) \| ([^\r\n]+)", re.ASCII)


def decision_reply(text, *, verified_owner, verified_original, card):
    """Return an answer-recording request, or None. Never execute its target."""
    if verified_owner is not True or not isinstance(text, str) or len(text) > 400:
        return None
    if any(char.isascii() and not char.isprintable() for char in text):
        return None
    match = _EXPLICIT.fullmatch(text)
    if match is None:
        return None
    decision_id, revision, value = match.groups()
    if (
        not isinstance(card, dict)
        or card.get("state") != "open"
        or card.get("id") != decision_id
        or card.get("revision") != int(revision)
        or verified_original != (decision_id, int(revision))
    ):
        return None
    entry = card.get("entry", {})
    basis = entry.get("basis_ref")
    options = entry.get("options")
    if not isinstance(basis, str) or not isinstance(options, list):
        return None
    if not value.strip() or len(value.encode()) > 300:
        return None
    if options and not any(isinstance(o, dict) and o.get("id") == value for o in options):
        return None
    return {
        "op": "decision-answer",
        "decision_id": decision_id,
        "revision": int(revision),
        "basis_ref": basis,
        ("choice_id" if options else "answer"): value,
    }
