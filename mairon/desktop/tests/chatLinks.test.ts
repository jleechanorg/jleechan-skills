import assert from "node:assert/strict";
import { test } from "node:test";
import { chatLinkParts } from "../src/chatLinks.ts";

test("chat HTTPS links preserve labels, punctuation and line breaks", () => {
  const text = "Read (https://example.invalid/a(b)?x=1&y=2).\nThen HTTPS://example.invalid/two!";
  const parts = chatLinkParts(text);
  assert.equal(parts.map(p => p.text).join(""), text);
  assert.deepEqual(parts.filter(p => p.href).map(p => [p.text, p.href]), [
    ["https://example.invalid/a(b)?x=1&y=2", "https://example.invalid/a(b)?x=1&y=2"],
    ["HTTPS://example.invalid/two", "https://example.invalid/two"],
  ]);
});

test("non-HTTPS, malformed, credentialed and nested destinations stay plain", () => {
  const text = "http://example.invalid file:///tmp/x javascript:https://example.invalid https://@example.invalid https:///bad https://bad\\path https://user:pass@example.invalid";
  assert.deepEqual(chatLinkParts(text), [{ text }]);
});
