"""Pure release admission: call after a fresh main ref and exact per-target ledger read.

A pulse is only a wakeup, not release authority or candidate identity. The
caller must re-read main and acquire the target's real single-flight lock
before making a side effect. This module starts no schedule, action or install.
"""
import re

_SHA = re.compile(r'[a-f0-9]{40}\Z')
_TARGETS = frozenset({'ios', 'mac', 'iphone'})
_RECONCILE = frozenset({'reserved', 'submitted', 'uncertain'})


def _sha(value):
    return isinstance(value, str) and bool(_SHA.fullmatch(value))


def decide(target, latest, pulse, *, active=None, delivered=None, deployment_enabled=False):
    if not isinstance(target, str) or target not in _TARGETS or not _sha(latest):
        return ('hold', latest)
    if not isinstance(pulse, tuple) or len(pulse) != 2:
        return ('hold', latest)
    event, event_sha = pulse
    if not isinstance(event, str) or event not in ('push', 'repair'):
        return ('hold', latest)
    if (event == 'push' or event_sha is not None) and not _sha(event_sha):
        return ('hold', latest)
    if delivered is not None and not _sha(delivered):
        return ('hold', latest)
    if active is not None:
        if not isinstance(active, tuple) or len(active) != 2 or not _sha(active[0]):
            return ('hold', latest)
        in_flight, state = active
        if not isinstance(state, str):
            return ('hold', latest)
        if state in _RECONCILE:
            # Never cancel or re-upload when external effects might have happened.
            return ('reconcile', in_flight)
        if state != 'preparing':
            return ('hold', latest)
        if deployment_enabled is not True:
            return ('wait', in_flight)
        # Supersede applies only to speculative work that cannot write. A
        # fresh caller must see that preparation stop before starting another.
        return ('wait', latest) if in_flight == latest else ('supersede_preparation', latest)
    if delivered == latest:
        return ('already_done', latest)
    if deployment_enabled is not True:
        return ('disabled', latest)
    if target == 'iphone':
        # A TestFlight receipt isn't a device install or authorization for it.
        return ('await_device_authority', latest)
    return ('prepare', latest)
