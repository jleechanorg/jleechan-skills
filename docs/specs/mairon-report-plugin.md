# Mairon Report Plugin

## Outcome

Keep the Mairon hourly scorecard available as an explicitly installed plugin
while excluding its owner-specific repository, assistant and escalation
assumptions from the generic skill catalog.

## Non-goals

Do not redesign the scorecard workflow, change its data sources or reporting
rules, or make it discoverable by default to generic catalog users. Do not add
runtime configuration or broaden support to arbitrary organizations.

## Acceptance

- The `mairon-report` skill and command are under `plugins/mairon-report/`.
- Marketplace and plugin manifests validate, agree on the plugin name, and the
  marketplace source resolves to the plugin directory.
- The command resolves the skill under `CLAUDE_PLUGIN_ROOT`.
- The scorecard documents four active states. `PAUSED (by design)` remains an
  exception for Claude Duet, which is left untouched.
- Escalation refers to the operator without a personal name.
- The actual plugin validator discovers the skill and command, and an isolated
  local marketplace install places both components under the selected plugin.

## User stories

As a user who explicitly installs this owner-specific plugin, I can invoke the
existing hourly report workflow. As a developer installing the generic skill
catalog, I do not receive this workflow or its private operating assumptions.

## Proof plan

Run `claude plugin validate` against the plugin and an isolated marketplace
containing only this plugin. Install it using `claude plugin marketplace add`
and `claude plugin install` with an isolated Claude config under managed Scratch.
Check the installed skill and command paths and read back their contents. This
verifies packaging and discovery, not the report's live data collection or
owner-specific workflow behavior.

## Mock exemption

No interface, layout, application flow or displayed data changes. The installer
test uses isolated filesystem inputs and the real installer. It does not install
or activate the plugin in the operator's normal Claude environment.

## Risk

The plugin intentionally retains owner-specific repository and assistant
assumptions, so it must stay opt-in. A valid manifest and successful install do
not establish that those private data sources are available or that a generated
scorecard is factually complete.
