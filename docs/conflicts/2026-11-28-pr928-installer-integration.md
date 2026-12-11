# Merge resolution: installer guard branch into PR #928 — 2026-11-28

Merged installer candidate `d3829f9e05952ba49c385fab6129ea888df627e7` into timer candidate `8020056bfd50b90adbce44fe3a2777039d02e1fb`.

## `tests/test_prw_usage_installer.py`

- Hunk group 1 (temporary installer context): **Combined** — retained the timer suite's `systemd_state` and `set_os` fixture handles, and retained the installer's `bin_dir` handle for creating fake executable commands. The handles serve independent systemd-state and shared-credential-checker tests, so both remain on the common fixture.

## Tests

- Before: `PYTEST_DEBUG_TEMPROOT=<Scratch> PYTHONDONTWRITEBYTECODE=1 pytest -p no:cacheprovider -q tests/test_prw_usage_installer.py` at timer candidate `8020056bfd50b90adbce44fe3a2777039d02e1fb` → 22 passed.
- After: same focused command with installer candidate merged → 24 passed.
- After: `PYTEST_DEBUG_TEMPROOT=<Scratch> PYTHONDONTWRITEBYTECODE=1 pytest -p no:cacheprovider -q tests/test_prw_metrics_installer.py` → 12 passed.
- After: `bash -n scripts/install-prw-local-usage.sh scripts/install-prw-metrics-launchd.sh scripts/run_prw_local_usage.sh scripts/check_prw_remote_credentials.sh` → passed.
- After: `git diff --cached --check` → passed.
