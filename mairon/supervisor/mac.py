"""Pure Mac observation policy. This never connects to or launches cmux."""
import math


def observe(first, second, *, resource_available=True):
    if resource_available is not True:
        return "unavailable"
    times = (first.get("at"), second.get("at"))
    sizes = (first.get("transcript_bytes"), second.get("transcript_bytes"))
    if (not first.get("session") or first["session"] != second.get("session")
            or any(capture.get("full") is not True for capture in (first, second))
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in times)
            or not 20 <= times[1] - times[0] <= 30
            or any(type(size) is not int or size < 0 for size in sizes)
            or sizes[1] < sizes[0]):
        return "reconcile"
    if second.get("process") is True or sizes[1] > sizes[0]:
        return "reattach"
    return "observation-only"
