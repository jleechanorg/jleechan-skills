import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { AttentionBadge } from '../src/attentionBadge.ts';

test('shared badge scenarios hold stale counts, cap the display and write the OS badge once', () => {
  let badge = new AttentionBadge();
  const steps = JSON.parse(readFileSync(new URL('../../fixtures/attention-badge.json', import.meta.url), 'utf8'));
  for (const step of steps) {
    if (step.restart) badge = new AttentionBadge(JSON.parse(JSON.stringify(badge.state)));
    const out = badge.update(step);
    assert.deepEqual(out, step.expect, step.note);
    if (step.applied && out.osWrite !== null) badge.didApply(out.osWrite);
  }
});

test('a late acknowledgement of an older write leads to one more write of the current count', () => {
  const badge = new AttentionBadge();
  const input = { bindingActive: true, allowed: true, decisions: 0 };
  assert.equal(badge.update({ ...input, unread: 5 }).osWrite, 5);
  assert.equal(badge.update({ ...input, unread: 2 }).osWrite, 2);
  badge.didApply(5);
  assert.equal(badge.update({ ...input, unread: 2 }).osWrite, 2);
  badge.didApply(2);
  assert.equal(badge.update({ ...input, unread: 2 }).osWrite, null);
});
