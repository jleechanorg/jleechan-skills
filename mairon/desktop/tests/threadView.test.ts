import { test } from "node:test";
import assert from "node:assert/strict";
import { replyCountLabel, selectThread, threadNotice } from "../src/threadSelection.ts";
import type { ThreadItem } from "../src/chatState.ts";

const row = (guid: string, ts: number, parent: string | null = null): ThreadItem => ({
  guid, ts, from_me: false, text: "synthetic " + guid,
  reply_to: parent ? { guid: parent, excerpt: "synthetic " + parent } : null,
  reactions: [], attachments: [], edited: false, retracted: false, origin: "external", turn: null,
});

test("a thread is the top loaded ancestor plus every nested reply, by time", () => {
  const items = [row("a", 1), row("x", 2), row("b", 5, "a"), row("c", 3, "a"), row("d", 4, "c"),
    row("y", 6, "x"), row("e", 4, "c")];
  const fromNested = selectThread(items, "c");
  assert.equal(fromNested.root?.guid, "a");
  assert.deepEqual(fromNested.replies.map((item) => item.guid), ["c", "d", "e", "b"]);
  assert.equal(fromNested.status, "complete");
  assert.equal(threadNotice(fromNested), "");
  assert.deepEqual(selectThread(items, "a").replies.map((item) => item.guid), ["c", "d", "e", "b"]);
  assert.deepEqual(selectThread(items, "x").replies.map((item) => item.guid), ["y"]);
});

test("missing and partial threads say so and never invent rows", () => {
  const items = [row("b", 2, "gone"), row("c", 3, "b")];
  const missing = selectThread(items, "gone");
  assert.equal(missing.status, "missing");
  assert.equal(missing.root, null);
  assert.match(threadNotice(missing), /isn't loaded/);
  const partial = selectThread(items, "c");
  assert.equal(partial.status, "partial");
  assert.equal(partial.root?.guid, "b");
  assert.deepEqual(partial.replies.map((item) => item.guid), ["c"]);
  assert.match(threadNotice(partial), /start of this thread/);
});

test("a reply cycle in relay data cannot loop", () => {
  const items = [row("a", 1, "b"), row("b", 2, "a")];
  const selection = selectThread(items, "a");
  assert.ok(selection.root);
  assert.equal(selection.replies.length, 1);
  assert.equal(replyCountLabel(1), "1 reply");
  assert.equal(replyCountLabel(2), "2 replies");
});
