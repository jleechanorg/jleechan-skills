import assert from 'node:assert/strict';
import { safeQuotaURL, remainingPercent } from '../scripts/dot_quota.mjs';
assert.equal(safeQuotaURL('https://chatgpt.com/usage'), 'https://chatgpt.com/usage');
for (const url of ['https://example.test/usage', 'https://chatgpt.com/c/usage-test',
                   'https://chatgpt.com/dots/home', 'http://chatgpt.com/usage']) {
  assert.equal(safeQuotaURL(url), null);
}
assert.equal(remainingPercent('42% remaining'), 42);
assert.equal(remainingPercent('0% left'), 0);
assert.equal(remainingPercent('92.5% available'), 92.5);
for (const text of ['Your progress is 42%', '102% remaining', '-2% left',
                    '3% remaining\n99% remaining', '12% used']) {
  assert.equal(remainingPercent(text), null);
}
console.log('quota route and parser OK');
