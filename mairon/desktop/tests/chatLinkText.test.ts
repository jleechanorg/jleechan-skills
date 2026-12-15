import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const require = createRequire(import.meta.url);

test("ChatLinkText renders only explicit HTTPS anchors and preserves visible punctuation", async () => {
  const result = await build({
    entryPoints: [new URL("../src/ChatLinkText.tsx", import.meta.url).pathname],
    bundle: true, write: false, jsx: "automatic", platform: "node", format: "cjs",
    packages: "external",
  });
  const mod = { exports: {} as { ChatLinkText?: Parameters<typeof createElement>[0] } };
  new Function("require", "module", result.outputFiles[0].text)(require, mod);
  assert.ok(mod.exports.ChatLinkText);
  const html = renderToStaticMarkup(createElement(mod.exports.ChatLinkText, {
    text: "Read (https://example.invalid/a?b=1&c=2). Leave file:///tmp/demo as text.",
  }));
  assert.equal((html.match(/<a\b/g) ?? []).length, 1);
  assert.match(html, /href="https:\/\/example\.invalid\/a\?b=1&amp;c=2"/);
  assert.match(html, /target="_blank"/);
  assert.match(html, /rel="noopener noreferrer"/);
  assert.match(html, /referrerPolicy="no-referrer"/i);
  assert.match(html, /^Read \(<a\b.*>https:\/\/example\.invalid\/a\?b=1&amp;c=2<\/a>\)\. Leave file:\/\/\/tmp\/demo as text\.$/);
});
