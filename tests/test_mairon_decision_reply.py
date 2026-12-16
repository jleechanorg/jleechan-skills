from scripts.mairon_decision_reply import decision_reply


ID = "a" * 64
CARD = {"id": ID, "revision": 2, "state": "open", "entry": {"basis_ref": "fixture-basis", "options": [{"id": "wait"}]}}


def check(text, *, owner=True, original=(ID, 2), card=CARD):
    return decision_reply(text, verified_owner=owner, verified_original=original, card=card)


def test_exact_revision_and_choice_return_only_a_receipt_request():
    assert check(f"DECISION {ID} 2 | wait") == {
        "op": "decision-answer", "decision_id": ID, "revision": 2,
        "basis_ref": "fixture-basis", "choice_id": "wait",
    }


def test_unknown_correlation_header_only_stale_and_wrong_actor_are_ignored():
    message = f"DECISION {ID} 2 | wait"
    assert check(message, owner=False) is None
    assert check(message, original=None) is None
    assert check(message, original=(ID, 1)) is None
    assert check(f"DECISION {ID} 1 | wait") is None
    assert check(f"DECISION {ID} 2 | ") is None
    assert check("yes") is None
    assert check(f"MAIRON {ID} | wait") is None
    assert check(message + "\nprivate text") is None
    assert check(f"DECISION {ID} 2 | execute") is None
