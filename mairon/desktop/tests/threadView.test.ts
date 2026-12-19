import { test } from "node:test";
import assert from "node:assert/strict";
import { replyCountLabel, selectThread, threadNotice, threadReplyCountLabel } from "../src/threadSelection.ts";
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
  assert.equal(threadReplyCountLabel(fromNested), "4 replies");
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
  assert.equal(threadReplyCountLabel(partial), "2 loaded replies");
  assert.equal(threadReplyCountLabel(selectThread([row("only", 1, "gone")], "only")), "1 loaded reply");
});

test("partial selection includes loaded sibling branches sharing the same missing parent", () => {
  const items = [row("branch-late", 5, "gone"), row("nested-late", 8, "branch-late"),
    row("branch-early", 2, "gone"), row("nested-early", 4, "branch-early"),
    row("unrelated-partial", 1, "other-missing")];
  for (const clicked of ["branch-late", "nested-late", "branch-early"]) {
    const result = selectThread(items, clicked);
    assert.equal(result.status, "partial");
    assert.equal(result.root?.guid, "branch-early");
    assert.equal(threadReplyCountLabel(result), "4 loaded replies");
    assert.deepEqual(result.replies.map(item => item.guid), ["nested-early", "branch-late", "nested-late"]);
  }
});

test("a reply cycle in relay data cannot loop", () => {
  const items = [row("a", 1, "b"), row("b", 2, "a")];
  const selection = selectThread(items, "a");
  assert.ok(selection.root);
  assert.equal(selection.replies.length, 1);
  assert.equal(replyCountLabel(1), "1 reply");
  assert.equal(replyCountLabel(2), "2 replies");
});
