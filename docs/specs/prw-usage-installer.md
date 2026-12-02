# Schedule the local PR workflow usage collector

## Outcome

Provide a pinned installer for the existing usage collector and let the dashboard installer read the collector's published feeds.

## Non-goals

The installer does not change how the collector calculates usage, change dashboard rendering, or activate a service during a default install. Linux instructions print unit text for manual setup.

## Acceptance

- A default install stages the collector and its launchd job at the selected source revision. Only explicit activation installs and starts the job.
- An already loaded collector requires explicit replacement. Operations address only the collector label.
- The collector serializes concurrent runs and forwards the configured remote, branch and machine label to the existing publisher.
- The dashboard installer accepts an optional usage-feed remote and preserves its default behavior without it.
- Installer options reject credential-bearing remotes. Printed cron and systemd arguments preserve supported quoting.

## User story

An operator can prepare the collector before enabling hourly collection, and configure the dashboard to consume the resulting feed.

## Proof plan

Run the two installer test modules against fixture homes and controlled service-manager commands. Cover default staging, explicit activation, replacement, quoting and credential rejection. Validate shell syntax, launchd plists and the repository contract suite.

## Visual verification

Only installer commands, generated job files and feed arguments change. The dashboard presentation stays the same.

## Risk

Explicit activation changes user service state, and an activated job can publish to its configured remote. Stubbed installer verification establishes command and file behavior. Live scheduling and publication require separate operational verification.
