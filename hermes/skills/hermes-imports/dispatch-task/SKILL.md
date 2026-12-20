---
name: dispatch-task
description: Prepare a task handoff without launching a worker.
---

# Task handoff

The former local dispatcher is retired. This skill does not launch, steer, replace,
or stop workers. It does not authorize a replacement runner.

Before preparing a handoff, identify the exact owner, repository, task or PR,
base/head, one-writer boundary, existing evidence, and allowed operations. Reuse
the incumbent and record duplicate or conflicting work rather than dispatching it.
Write down the acceptance checks and stop conditions. Do not change settings,
credentials, branches, or any running service merely to make a route available.

If an operator has already authorized an independent runner, provide the brief
and evidence to that runner under its existing scope. Otherwise continue the
authorized work inline, or report that no dispatch path is available. A prepared
brief is not an active worker.
