"""Admission for distinct Mairon TestFlight and development-install queues.

A pulse is a wake-up, never a candidate or an authority grant. Callers must
validate source and receipts and own the corresponding lock before effects.
"""
import argparse
import re

_SHA = re.compile(r'[a-f0-9]{40}\Z')
_DEV_TARGETS = frozenset({'mac-dev', 'iphone-dev'})
# mairon/release/README.md and internal-testflight.yml: after reservation,
# preserve the original upload identity; never cancel or replay an uncertain one.
_TESTFLIGHT_RECONCILE = frozenset({'reserved', 'submitted', 'uncertain'})
_DEV_RECONCILE = frozenset({'installing', 'uncertain'})
_UNKNOWN = object()


def _sha(value):
    return isinstance(value, str) and bool(_SHA.fullmatch(value))


def decide(target, latest, pulse, *, active=None, delivered=None,
           oldest_pending=_UNKNOWN, deployment_enabled=False):
    # AGENTS.md orders the two development installs through the existing
    # first-parent ledger (oldest first; tip when initializing an empty ledger).
    # The user approved tip coalescing for speculative TestFlight work on Dec 17.
    # Development install authority is not TestFlight distribution authority.
    dev = isinstance(target, str) and target in _DEV_TARGETS
    if (not dev and target != 'testflight') or not _sha(latest):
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
        if state in (_DEV_RECONCILE if dev else _TESTFLIGHT_RECONCILE):
            return ('reconcile', in_flight)
        if state != 'preparing':
            return ('hold', latest)
        # A disabled coordinator must keep existing custody visible. There is
        # nothing to wait on when it is disabled and idle.
        if deployment_enabled is not True:
            return ('wait', in_flight)
        if dev:
            return ('wait', in_flight) if oldest_pending == in_flight else ('hold', latest)
        return ('wait', latest) if in_flight == latest else ('supersede_preparation', latest)
    if dev:
        if oldest_pending is None and delivered == latest:
            return ('already_done', latest)
        if not _sha(oldest_pending) or oldest_pending == delivered:
            return ('hold', latest)
        candidate = oldest_pending
    else:
        if delivered == latest:
            return ('already_done', latest)
        candidate = latest
    if deployment_enabled is not True:
        return ('disabled', candidate)
    # Preparation is not a physical phone action, Apple submission or approval.
    return ('prepare', candidate)


def main():
    parser = argparse.ArgumentParser(description='Check an opt-in TestFlight tip immediately before reservation')
    parser.add_argument('source')
    parser.add_argument('latest')
    args = parser.parse_args()
    # Only the protected, serialized upload workflow calls this CLI. Its earlier
    # reservation-artifact/Apple checks own deduplication and release custody.
    proposal = decide('testflight', args.latest, ('push', args.source), deployment_enabled=True)
    if proposal != ('prepare', args.source):
        parser.exit(1, 'Debounced tip changed or could not be verified; stopped before reservation.\n')


if __name__ == '__main__':
    main()
