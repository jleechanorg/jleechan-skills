---
name: four-layer
description: Alias for 4layer, the Four-Layer Minimal Repro Testing Protocol.
disable-model-invocation: true
---

# Four-layer alias

Resolve and read `../4layer/SKILL.md` relative to this alias completely, then apply
that canonical workflow with the caller's arguments unchanged. On a catalog-only
runtime, resolve the exact skill name `4layer` and read its returned definition and
required bundled references. If it cannot be resolved, report the missing dependency;
do not substitute another workflow. The canonical skill owns the ladder, evidence
requirements, and authorization boundaries. Loading this alias does not authorize
a test run, provider call, or shared-state mutation by itself.
