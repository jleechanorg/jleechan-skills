"""Pure deadline arithmetic; not an independent watchdog."""
import math


def remaining(basis, *, boot_id, boottime, watchdog):
    start, deadline = basis.get("boottime"), basis.get("deadline")
    if (watchdog is not True or not boot_id or boot_id != basis.get("boot_id")
            or any(type(t) not in (int, float) or not math.isfinite(t)
                   for t in (start, deadline, boottime))
            or boottime < start):
        return 0
    return max(0, deadline - boottime)
