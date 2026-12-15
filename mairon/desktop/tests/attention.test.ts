import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { Attention } from '../src/attention.ts';

test('shared attention scenarios remain scoped and silent on replay', () => {
  let model = new Attention();
  const cases = JSON.parse(readFileSync(new URL('../../fixtures/attention.json', import.meta.url), 'utf8'));
  for (const step of cases) {
    if (step.restart) model = new Attention(JSON.parse(JSON.stringify(model.state)));
    assert.deepEqual(model.apply(step), { unread: step.unread, decisions: step.decisions, alerts: step.alerts });
  }
});
