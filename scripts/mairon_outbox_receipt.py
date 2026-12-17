"""Reference held-draft reducer for the opt-in protocol; not wired into a client."""


def may_release_held_draft(*, operation, http_status, receipt, expected, held_generation):
    """Only a reply to the original enqueue releases that exact submitted snapshot.

    Polling never clears editor text. The caller supplies an immutable local
    generation, unique for every draft edit, and a receipt from its own relay.
    """
    if operation != "app_outbox_enqueue" or http_status != 202 or not isinstance(receipt, dict):
        return False
    if expected.generation is None or expected.generation != held_generation:
        return False
    return (
        receipt.get("retry") == "status_only"
        and receipt.get("lane") == "instinct"
        and receipt.get("id") == expected.identifier
        and receipt.get("revision") == expected.revision
        and receipt.get("state") in ("queued", "dispatching", "accepted", "replied")
    )
