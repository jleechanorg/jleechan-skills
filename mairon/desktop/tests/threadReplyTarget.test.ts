import { test } from "node:test";
import assert from "node:assert/strict";
import { publishThreadLanes, selectThread, threadReplyTarget } from "../src/threadSelection.ts";
import type { ChatTurn, ThreadItem } from "../src/chatState.ts";

const LANE = { id: "instinct", revision: "rev-1", threaded_replies: true };
const item = (guid: string, ts: number, extra: Partial<ThreadItem> = {}): ThreadItem => ({
  guid, ts, from_me: false, text: "synthetic " + guid, reply_to: null,
  reactions: [], attachments: [], edited: false, retracted: false, origin: "external", turn: null, ...extra,
});
const reply = (guid: string, ts: number, parent: string) =>
  item(guid, ts, { reply_to: { guid: parent, excerpt: "synthetic " + parent } });
const turn = (id: string, extra: Partial<ChatTurn> = {}): ChatTurn => ({
  id, lane: "instinct", text: " Synthetic original ", reply: "Synthetic answer", state: "replied",
  createdAt: 1, messageId: "m-" + id, replyId: "r-" + id, revision: "rev-1", ...extra,
});

test("a thread replies only through its original's existing local target", () => {
  const items = [
    item("g-root", 1, { origin: "mairon", from_me: true, turn: { id: "t-root", state: "replied", answers: null } }),
    reply("g-r1", 2, "g-root"),
    item("g-answer", 3, { origin: "mairon", turn: { id: null, state: "replied", answers: "t-root" } }),
    reply("g-a1", 4, "g-answer"),
  ];
  const turns = [turn("t-root")];
  assert.deepEqual(threadReplyTarget(selectThread(items, "g-r1"), LANE, turns), {
    lane: "instinct", kind: "message_id", id: "m-t-root", text: "Synthetic original", revision: "rev-1",
  });
  assert.deepEqual(threadReplyTarget(selectThread(items, "g-a1"), LANE, turns), {
    lane: "instinct", kind: "reply_id", id: "r-t-root", text: "Synthetic answer", revision: "rev-1",
  });
});

test("a thread fails closed without a valid existing target", () => {
  const rooted = (extra: Partial<ThreadItem> = {}) => [
    item("g-root", 1, { origin: "mairon", turn: { id: "t-root", state: "replied", answers: null }, ...extra }),
    reply("g-r1", 2, "g-root"),
  ];
  const pick = (items: ThreadItem[]) => selectThread(items, "g-r1");
  const turns = [turn("t-root")];
  // External original, unknown local turn, retracted original.
  assert.equal(threadReplyTarget(pick([item("g-root", 1), reply("g-r1", 2, "g-root")]), LANE, turns), null);
  assert.equal(threadReplyTarget(pick(rooted()), LANE, []), null);
  assert.equal(threadReplyTarget(pick(rooted({ retracted: true })), LANE, turns), null);
  // Original not loaded: the earliest loaded row is not the original.
  assert.equal(threadReplyTarget(selectThread([reply("g-mid", 1, "g-gone"), reply("g-r1", 2, "g-mid")], "g-r1"), LANE, turns), null);
  // Destination missing, without threaded replies, or without a revision.
  assert.equal(threadReplyTarget(pick(rooted()), undefined, turns), null);
  assert.equal(threadReplyTarget(pick(rooted()), { ...LANE, threaded_replies: false }, turns), null);
  assert.equal(threadReplyTarget(pick(rooted()), { id: "instinct", threaded_replies: true }, turns), null);
  // Revision changed since the original was sent, or the turn belongs to another lane.
  assert.equal(threadReplyTarget(pick(rooted()), { ...LANE, revision: "rev-2" }, turns), null);
  assert.equal(threadReplyTarget(pick(rooted()), LANE, [turn("t-root", { revision: undefined })]), null);
  assert.equal(threadReplyTarget(pick(rooted()), LANE, [turn("t-root", { lane: "mac" })]), null);
  // No sent id or no text to quote.
  assert.equal(threadReplyTarget(pick(rooted()), LANE, [turn("t-root", { messageId: undefined })]), null);
  assert.equal(threadReplyTarget(pick(rooted()), LANE, [turn("t-root", { text: "  " })]), null);
  // Missing selection.
  assert.equal(threadReplyTarget(null, LANE, turns), null);
  assert.equal(threadReplyTarget(selectThread([], "g-r1"), LANE, turns), null);
});


test("duplicate current local IDs have no target in either order, for originals or answers", () => {
  const rows = [
    item("g-root", 1, { origin: "mairon", turn: { id: "t-root", state: "replied", answers: null } }),
    reply("g-r1", 2, "g-root"),
    item("g-answer", 3, { origin: "mairon", turn: { id: null, state: "replied", answers: "t-root" } }),
    reply("g-a1", 4, "g-answer"),
  ];
  const original = turn("t-root");
  const competing = turn("t-root", { messageId: "m-other", replyId: "r-other" });
  const malformed = turn("t-root", { messageId: undefined, replyId: undefined });
  for (const guid of ["g-r1", "g-a1"]) {
    const selection = selectThread(rows, guid);
    for (const duplicate of [competing, malformed, { ...original }]) {
      assert.equal(threadReplyTarget(selection, LANE, [original, duplicate]), null);
      assert.equal(threadReplyTarget(selection, LANE, [duplicate, original]), null);
    }
    for (const unrelated of [turn("t-root", { lane: "mac" }), turn("t-root", { revision: "rev-old" })]) {
      assert.deepEqual(threadReplyTarget(selection, LANE, [unrelated, original]),
        threadReplyTarget(selection, LANE, [original]));
    }
  }
});


test("an accepted lane refresh closes the stale thread grant before the UI can render", () => {
  const old = {...LANE, online: true};
  const next = {...LANE, revision: "rev-2", threaded_replies: false, online: false};
  const guard = {current: {lanes: [old], supported: true}};
  const items = [item("g-root",1,{turn:{id:"t-root", state:"replied",answers:null}}), reply("g-r1",2,"g-root")];
  const selection = selectThread(items, "g-r1");
  let submissions = 0;
  const guardSend = () => {
    const lane = guard.current.lanes[0];
    if (lane?.online && threadReplyTarget(selection,lane,[turn("t-root")])) submissions++;
  };
  assert.notEqual(threadReplyTarget(selection,old,[turn("t-root")]),null);
  publishThreadLanes(guard,[next], () => guardSend());
  assert.equal(submissions,0);
  assert.deepEqual(guard.current,{lanes:[next],supported:true});
});
