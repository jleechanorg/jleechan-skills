---
name: agy-dot-coordinator
description: Temporary compatibility pointer to CLI-neutral dot-coordinator.
disable-model-invocation: true
---

Read and follow `../dot-coordinator/SKILL.md`. This package forwards existing paths only; it owns no separate state, locks or schedules. New callers use dot-coordinator. Retain until separately approved host migration retires every old caller.
