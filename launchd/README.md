# Daily spending report: launchd dry run

This template is not installed and cannot send email or text. It runs only the two checked-in synthetic fixtures through the existing forecast and email formatter. It does not connect to a financial service, accept live data, or write report content to disk or logs.

From the repo root, verify both paths:

```sh
python3 scripts/daily_spend_dry_run.py --scenario over
python3 scripts/daily_spend_dry_run.py --scenario on-track
plutil -lint launchd/com.finance.daily-spend-dry-run.plist.example
```

The template targets 8:00 AM in the Mac's local timezone. Keep the 8:00 AM Pacific requirement in mind if the Mac's timezone changes. Exact delivery also depends on the Mac being online and on a logged-in user session for a LaunchAgent. Do not install this template as a sender or switch off the current report.

A sending job needs a supported read-only finance input, an approved unattended mail identity, and the existing over-target text path. Verify the sources and both notification routes with synthetic inputs before cutover. Use a per-Pacific-date delivery record and coordinate ownership so only one sender is enabled. Log status only, not report data, addresses or secrets. The renderer's `--email` CLI writes to fixed paths in `/tmp`; unattended work should call the Python formatter in memory instead.
