import assert from "node:assert/strict";
import test from "node:test";
import { parsePairedAssistantDirectory, projectAssistantDirectory } from "../src/assistantDirectory.ts";
import type { AssistantRoomReceipt, AssistantRosterEntry, AssistantWorkReceipt } from "../src/assistantDirectory.ts";

const registration = { revision: "r1", accountBinding: "synthetic-binding" };
const roster: AssistantRosterEntry[] = Array.from({ length: 8 }, (_, n) => ({
  id: `assistant-${n}`,
  name: n < 2 ? "Twin" : `Assistant ${n}`,
  registration: n === 2 ? null : registration,
}));
const proof = { assistantId: "assistant-0", ...registration, observedAt: 120, expiresAt: 200 };
const working: AssistantWorkReceipt = { ...proof, work: { state: "working", title: "Inspecting a draft" } };
const idle: AssistantWorkReceipt = { ...proof, observedAt: 140, work: { state: "idle" } };
const room: AssistantRoomReceipt = { ...proof, url: "https://rooms.example.invalid/c/synthetic" };
const roomOrigins = new Set(["https://rooms.example.invalid"]);
const project = (workReceipts: AssistantWorkReceipt[] = [], roomReceipts: AssistantRoomReceipt[] = [], now = 160) =>
  projectAssistantDirectory({ roster, workReceipts, roomReceipts, now, roomOrigins });

test("keeps duplicate names distinct and preserves missing registration versus missing status", () => {
  const rows = project([working, { ...idle, assistantId: "assistant-2" }]);
  assert.deepEqual(rows.map(r => r.id), roster.map(r => r.id));
  assert.equal(rows[0].name, rows[1].name);
  assert.deepEqual(rows[0].work, working.work);
  assert.deepEqual(rows[1].work, { state: "unknown" });
  assert.equal(rows[2].registration, "not-registered");
  assert.deepEqual(rows[2].work, { state: "unknown" });
  assert.equal(rows[2].lastVerifiedAt, null);
});

test("uses latest exact receipt independent of arrival order and ignores stale identity or future time", () => {
  const wrong: AssistantWorkReceipt = { ...working, observedAt: 145, revision: "r0" };
  const wrongAccount: AssistantWorkReceipt = { ...working, observedAt: 146, accountBinding: "old" };
  const future = { ...working, observedAt: 161 };
  const all = [wrong, idle, future, wrongAccount, working];
  for (const receipts of [all, all.slice().reverse()]) {
    const first = project(receipts)[0];
    assert.deepEqual(first.work, { state: "idle" });
    assert.equal(first.lastVerifiedAt, idle.observedAt);
  }
});

test("expired latest receipt is stale, without falling back to older work or leaking its title", () => {
  const first = project([working, { ...idle, expiresAt: 160 }])[0];
  assert.deepEqual(first.work, { state: "stale" });
  assert.equal(first.lastVerifiedAt, idle.observedAt);
});

test("same-time contradictions fail closed, while exact duplicates are harmless", () => {
  const conflict = { ...idle, observedAt: working.observedAt };
  for (const receipts of [[working, conflict], [conflict, working]]) {
    assert.deepEqual(project(receipts)[0].work, { state: "unknown" });
  }
  assert.deepEqual(project([working, { ...working }])[0].work, working.work);
});

test("only a fresh, exact room binding to an allowed HTTPS origin is exposed", () => {
  const first = project([], [room])[0];
  assert.equal(first.room, room.url);
  assert.equal(first.lastVerifiedAt, null);
  for (const noRoom of [
    { ...room, expiresAt: 160 }, { ...room, revision: "r0" }, { ...room, accountBinding: "wrong" },
    { ...room, url: "https://rooms.example.invalid.evil.invalid/c/synthetic" },
    { ...room, url: "https://u:p@rooms.example.invalid/c/synthetic" }, { ...room, url: "file:///tmp/room" },
  ]) assert.equal(project([], [noRoom])[0].room, null);
  assert.equal(project([], [room, { ...room, url: "https://rooms.example.invalid/c/other" }])[0].room, null);
  assert.equal(project([], [{ ...room, assistantId: "assistant-2" }])[2].room, null);
});


test("V1 relay read preserves registered/unregistered while discarding unsupported data", () => {
  const rows = parsePairedAssistantDirectory({ assistants: [
    { id: "first", name: "Twin", registered: true, room: "https://fake.invalid", work: { state: "idle" } },
    { id: "second", name: "Twin", registered: false },
  ] });
  assert.deepEqual(rows.map(row => [row.id, row.registration, row.work.state, row.room]), [
    ["first", "registered", "unknown", null], ["second", "not-registered", "unknown", null],
  ]);
  assert.throws(() => parsePairedAssistantDirectory({ assistants: [{ id: "first", name: "Bad", registered: "yes" }] }));
  const repeat = { id: "first", name: "Twin", registered: true };
  assert.throws(() => parsePairedAssistantDirectory({ assistants: [repeat, repeat] }));
});


test("accepts only nonnegative exact registered handoff counts and never infers live work", () => {
  const handoffs = { unconfirmed: 0, awaitingReply: 5, replyRecorded: 7 };
  const make = (registered: boolean, value: unknown) => parsePairedAssistantDirectory({ assistants: [
    { id: "seat", name: "Fixture", registered, handoffs: value },
  ] })[0];
  assert.deepEqual(make(true, handoffs).handoffs, handoffs);
  assert.deepEqual(make(true, handoffs).work, { state: "unknown" });
  assert.equal(make(false, handoffs).handoffs, undefined);
  assert.equal(make(true, { ...handoffs, replyRecorded: -1 }).handoffs, undefined);
});
