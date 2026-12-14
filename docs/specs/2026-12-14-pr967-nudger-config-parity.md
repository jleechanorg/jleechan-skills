# PR #967: Keep nudger commands aligned with scheduler config

## Outcome

When the nudger CLI omits `--config`, it uses the effective config selected by the installed launchd scheduler. A named-lane retry never reads or changes the default lane's SQLite receipts without an explicit config. `retry-now` reports success only when it actually made a matching receipt due.

## Non-goals

- No systemd scheduler config discovery or portable named-lane-to-config mapping.
- No application UI, API, schema, model, deployment, or scheduler implementation changes.
- No live scheduler kick or edit to a machine's installed plist/config during verification.
- No automatic merge or change to the operator-controlled `--kick` behavior.

## Acceptance

1. Scheduler `ProgramArguments` are scanned in order; the last valid `--config PATH` or `--config=PATH` wins, including a path containing `=`. An explicit CLI `--config` takes precedence.
2. Missing, malformed, or unusable scheduler plists fall back to the existing shared `CONFIG` default without a traceback.
3. `retry-now --name <non-default>` without explicit CLI `--config` exits nonzero before loading config, reading or writing SQLite receipts, or kicking a scheduler.
4. `retry-now` prints that a PR “is due now” only when an SQLite receipt row was updated. A missing row without `--kick` exits nonzero; with `--kick`, it reports the tick start and that the row or database was unchanged/absent.
5. Focused regressions exercise the effective config selection, malformed plist cases, explicit precedence, named-lane state isolation, and missing-row retry result. Current-head `contract-tests` pass.

## User stories

- An operator who runs a CLI command without `--config` uses the scheduler's configured file, avoiding writes to a different disabled default.
- An operator who requests a non-default retry without identifying that lane's config gets a clear error before any state change.
- An operator can tell whether `retry-now` changed receipt state or only started a scheduler tick.

These are operator-visible CLI changes; no app or end-user surface changes.

## Proof plan

- Run `python3 -m unittest discover -s tests -p test_pr_nudger_round.py` at the candidate; the suite has 31 tests.
- Run the current-head hosted `contract-tests` check and `git diff --check`.
- Preserve the Mairon archive/RED-GREEN and Mac/Linux excerpt receipts at `22e05480877770c6f449d6b6ddf361c52f507df8` as historical evidence for the config-selection delta only; they do not prove later `retry_now` behavior.
- Inspect the full base-to-head diff and `default_config`, `retry_now`, and `main` execution paths. No live scheduler or service is accessed.

## Mock exemption

The regression tests use real temporary config files and real SQLite databases to verify state selection and row updates. They replace `subprocess.run` only around scheduler-kick cases, because invoking `launchctl` or `systemctl` against a live user service is outside the test claim. This change adds no service boundary; no live scheduler integration run is required.

## Risk

- Default scheduler discovery remains launchd-plist based. If the plist is absent, malformed, or unusable, fallback to `CONFIG` is silent; operators can provide explicit `--config` to select a known file.
- There is no portable lane-to-config mapping. A non-default lane therefore requires explicit CLI `--config`, and an omitted path fails closed before receipt state changes.
- `--kick` continues to start the selected scheduler when requested; tests patch that external action and verify the CLI's local state/result reporting.
