# PR Stage 5 Zero-LLM Scanner Design (`/sq`)

**Status:** Draft PR (opt-in mode; default observe-only)
**Reuses:** `scripts/pr_owner_nudger.py`, `scripts/render_pr_owner_nudger.py`, `scripts/run_pr_owner_nudger.sh`, `launchd/org.prw.pr-owner-nudger.plist.template`, `systemd/pr-owner-nudger.{service,timer}.template`

## Goal

Add an optional 10-minute, **zero-LLM-token** PR Stage 5 scanner as a mode of the existing `pr-owner-nudger` scheduler (no duplicate scheduler, no new launchd/systemd templates, no external dependencies).

## Architecture & Reuse

| Concern | Reused Component | New / Extended Behavior |
|---|---|---|
| 10-minute schedule | `launchd/org.prw.pr-owner-nudger.plist.template` (`StartInterval=600`, `ProcessType=Interactive`) & `systemd/pr-owner-nudger.{service,timer}.template` (`OnCalendar=*:0/10`) | Zero template edits |
| Scheduler rendering | `scripts/render_pr_owner_nudger.py` | Optional `--mode {nudger,stage5-scan}` (default `nudger`) and opt-in `--auto-merge` (requires `--mode stage5-scan --apply`) |
| Entry wrapper | `scripts/run_pr_owner_nudger.sh` | Zero edits (loads shell profile + `gh auth token`, execs `pr_owner_nudger.py`) |
| CLI dispatch | `scripts/pr_owner_nudger.py` | Optional `--stage5-scan` flag delegates to `scripts/pr_stage5_scanner.py`; existing nudger tick untouched |
| Stage 5 & CI checks | `pr_owner_nudger.pr_status()`, `pr_owner_nudger._ci_states()`, `pr_owner_nudger.repo_slug()` | Reused verbatim to evaluate `FINAL_READY` and CI rollup attempts |
| Classification, dedup, coordinator notify, opt-in merge | — | `scripts/pr_stage5_scanner.py` (stdlib-only Python 3.9+) |

## Deterministic Classification (Zero LLM Tokens)

Each open PR is fetched via a single paginated GitHub GraphQL query (`pullRequests(states: OPEN, first: 50)`), then classified deterministically in this order:

1. **Skip (`None` / `SKIPPED_DRAFT`):**
   - `state != "OPEN"` -> skipped.
   - `isDraft == true` -> `SKIPPED_DRAFT` (silent).
2. **Hold / Sensitive (`NEEDS_HUMAN`):**
   - Hold label (`hold`, `do-not-merge`, `do not merge`, `blocked`, `waiting`, `waiting-human`, `status:hold`, `status:blocked`, `status:waiting`) -> `NEEDS_HUMAN`.
   - Hold title marker (`[blocked]`, `[hold]`, `[waiting]`, `[waiting human]`, `[wip]`, `[do-not-merge]`) -> `NEEDS_HUMAN`.
   - Sensitive deployment/billing keyword (`prod deploy`, `production deploy`, `payments switch`, `payment switch`, `stripe live`, `prod-deploy`, `production-deploy`, `payments-switch`, `payment-switch`) in title, labels, or unnegated body lines -> `NEEDS_HUMAN`.
3. **Readiness gate (`NOT_READY`, silent):**
   - `mergeable != "MERGEABLE"` or `mergeStateStatus != "CLEAN"` or `ci_status != "reported_success"` or `reviewDecision == "CHANGES_REQUESTED"` -> `NOT_READY`.
4. **Diff bounds (`NEEDS_HUMAN`):**
   - Missing file stats, truncated `files` (`hasNextPage == true`), or truncated `labels` (`hasNextPage == true`) -> `NEEDS_HUMAN` (fail closed).
   - Non-production paths: docs (`docs/`, `*.md`, `*.mdx`, `*.rst`, `*.adoc`, `*.txt`, `README*`, `CHANGELOG*`, `CONTRIBUTING*`, `LICENSE*`, `NOTICE*`), CI (`.github/`, `.circleci/`, `.gitlab-ci*`, `.buildkite/`), tests (`tests/`, `test/`, `__tests__/`, `spec/`, `e2e/`, `integration_tests/`, `test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`), and logging (`logs/`, `logging/`, `*.log`).
   - `prod_lines = sum(additions + deletions for f in files if not is_non_prod_path(f.path))`.
   - `prod_lines > 150` -> `NEEDS_HUMAN`.
5. **Stage 5 receipt & idle grace gate:**
   - If Stage 5 `FINAL_READY` receipt is missing (`pr_status(pr) != "final_ready"`):
     - If `review_idle_minutes > 0` (default **`15`**) and `now - last_commit_time < review_idle_minutes * 60` (using head commit `committedDate`, falling back to `authoredDate`) -> `WAITING_GRACE` (silent; avoids dispatching reviews during rapid push-fix bursts).
     - If `last_commit_time` is missing or unparseable -> fail safe to `NEEDS_CLOUD_REVIEW` (`reason: missing_stage5_review_receipt_commit_time_unavailable`) so no green PR sits forgotten.
     - Otherwise (`now - last_commit_time >= review_idle_minutes * 60`, or `review_idle_minutes == 0`) -> `NEEDS_CLOUD_REVIEW`.
   - Otherwise -> `AUTO_MERGE_ELIGIBLE` (reason `docs_ci_tests_logging_only` if all files are non-production, else `prod_lines_le_150`).

Note: `last_commit_at` and `idle_seconds` are emitted for observability only and are intentionally excluded from the SHA-256 dedup fingerprint so unchanged PRs never re-ping across ticks.

## Coordinator Target Resolution

Because `launchd` and `systemd` timers do not inherit the launching terminal's environment, the kicking-off session target is stored explicitly in the mode-`0600` config JSON:

```json
{
  "enabled": true,
  "state_dir": "~/.local/state/pr-owner-nudger-stage5",
  "repos": ["jleechanorg/jleechan-skills"],
  "review_idle_minutes": 15,
  "auto_merge": false,
  "merge_method": "squash",
  "coordinator": {
    "transport": "auto",
    "cmux_workspace": "workspace:1",
    "cmux_surface": "surface:2",
    "cmux_bin": "cmux",
    "tmux_target": "coord:0.0",
    "tmux_bin": "tmux"
  }
}
```

- **macOS (`darwin`) with `transport: "auto"`:** prefers `cmux` (`cmux send --workspace <ws> --surface <sf> <line>` + `cmux send-key ... enter`) when `cmux_workspace` and `cmux_surface` are configured and `cmux` is available; otherwise falls back to `tmux` if configured.
- **Linux (`linux`) with `transport: "auto"`:** prefers `tmux` (`tmux send-keys -t <target> -l <line>` + `tmux send-keys -t <target> Enter`) when `tmux_target` is configured and `tmux` is available — works headlessly with **no Mac online**.
- Explicit `transport: "cmux"` or `"tmux"` overrides auto-detection.
- Messages are sanitized to a single printable line (no newlines or control characters) before sending.

## SHA-256 Dedup Contract

State lives in `<state_dir>/stage5_scanner.sqlite3` (separate from `receipts.sqlite3` to avoid schema or lock coupling with owner nudging):

```sql
CREATE TABLE IF NOT EXISTS scan_state (
    repo TEXT NOT NULL,
    number INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    classification TEXT NOT NULL,
    head_sha TEXT NOT NULL,
    notified_at REAL NOT NULL,
    PRIMARY KEY (repo, number)
);
```

- Fingerprint is the lowercase SHA-256 hex digest of the canonical sorted-key JSON of `{repo, number, head_sha, classification, reason, prod_lines, non_prod_only}`.
- Unchanged ticks (same fingerprint already recorded) emit `deduped: true` and send **zero** notifications.
- Fingerprints are persisted **only after** the coordinator transport succeeds, so transient transport failures retry on the next tick.
- When a PR leaves the actionable set on a **successfully scanned** repo, its `scan_state` row is deleted so returning to actionable state notifies again. Failed repo fetches never delete prior dedup rows.

## Safety & Opt-In Controls

- **Default observe-only:** running without `--apply` never sends notifications, never writes SQLite, and never merges PRs.
- **`--apply` without `--auto-merge`:** sends deduped coordinator notifications only; zero merges.
- **`--apply --auto-merge`:** merges **only** `AUTO_MERGE_ELIGIBLE` PRs using `gh pr merge <num> -R <repo> --<method> --match-head-commit <sha>`, and refuses if config sets `"auto_merge": false` or `"enabled"` is not `true`.
- **`render_pr_owner_nudger.py`** refuses `--auto-merge` unless both `--mode stage5-scan` and `--apply` are explicitly supplied.

## Usage

### Direct run (observe-only)
```bash
python3 scripts/pr_stage5_scanner.py --config "$CONFIG"
```

### macOS (`launchd` + `cmux`)
```bash
python3 scripts/render_pr_owner_nudger.py launchd \
  --mode stage5-scan \
  --name pr-stage5-scanner \
  --config "$CONFIG" \
  --output "$STAGE" \
  --apply
plutil -lint "$STAGE/org.prw.pr-stage5-scanner.plist"
```
(Add `--auto-merge` only when explicitly opting in to merging `AUTO_MERGE_ELIGIBLE` PRs.)

### Linux headless (`systemd` user timer + `tmux`, no Mac required)
```bash
python3 scripts/render_pr_owner_nudger.py systemd \
  --mode stage5-scan \
  --name pr-stage5-scanner \
  --config "$CONFIG" \
  --output "$STAGE" \
  --apply
systemd-analyze --user verify "$STAGE"/pr-stage5-scanner.{service,timer}
```
Requires `loginctl enable-linger "$USER"` and a running `tmux` target matching `coordinator.tmux_target`.

## Limitations

- Path-based non-production detection treats docs/CI/tests/logging file paths as non-production; it does not parse hunks for logging-only edits inside production source files (fails safe by counting those lines toward `prod_lines`).
- PRs with >100 changed files or >100 labels fail closed to `NEEDS_HUMAN` rather than guessing `prod_lines`.
- Auto-merge does not substitute for repository branch-protection rules or operator holds not encoded in labels/title/body.
