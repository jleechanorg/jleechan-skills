"""Evidence inspection only; process discovery must be provided by the host."""
import re


def inspect_attempt(journal, work, generation, step, observation):
    key = (work, generation, step)
    attempt = journal.attempt(*key)
    if attempt is None:
        return "unknown"
    if attempt["state"] == "verified":
        return "verified"
    receipt = observation.get("receipt")
    if isinstance(receipt, dict):
        digest = receipt.get("artifact_digest")
        if (receipt.get("argv") == attempt["argv"] and receipt.get("checkout") == attempt["checkout"]
                and type(receipt.get("exit_code")) is int and isinstance(digest, str)
                and re.fullmatch("[0-9a-f]{64}", digest)
                and digest == observation.get("observed_digest")):
            journal.evidence(*key, receipt)
            return "verified"
    if observation.get("active_attempt") == key:
        return "reattach"
    return "reconcile"
