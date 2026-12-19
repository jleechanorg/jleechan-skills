import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { AppHistoryChanged, SnapshotReads, appRows, collectAppHistory } from "../src/appHistory.ts";
import type { AppEntry } from "../src/appHistory.ts";

const REVISION = "r".repeat(64);
const id = (n: number) => `00000000-0000-4000-8000-${n.toString().padStart(12, "0")}`;
type Turn = {accepted: number; text: string; state: "pending" | "replied" | "removed"; answer: string | null};

// Authoritative saved history for the current Instinct conversation. An answer is frozen only by
// the relay's exact correlation (MAIRON <uuid> reply or one native reply edge), never by text or time.
function relay() {
  const turns = new Map<string, Turn>();
  const entries = (): AppEntry[] => [...turns.entries()].map(([key, turn]) => ({
    id: key, accepted_at: turn.accepted, parent_id: null, parent_kind: null,
    ...(turn.state === "removed" ? {state: "removed" as const}
      : {state: "accepted" as const, text: turn.text, answer: turn.state === "replied" ? turn.answer : null}),
  })).sort((a, b) => a.accepted_at - b.accepted_at || (a.id < b.id ? -1 : 1));
  // A frozen copy of one moment, so a read that started earlier can be delivered late.
  const freeze = (size = 2) => {
    const all = entries(), sha = createHash("sha256").update(REVISION + JSON.stringify(all)).digest("hex");
    return (cursor?: string) => {
      const start = cursor ? Number(cursor.split(".")[1]) : 0, end = Math.min(all.length, start + size);
      return {revision: REVISION, snapshot: sha, entries: all.slice(start, end), next: end < all.length ? `${sha}.${end}` : null};
    };
  };
  return {
    accept(key: string, accepted: number, text: string) { turns.set(key, {accepted, text, state: "pending", answer: null}); },
    correlatedAnswer(key: string, answer: string) { const turn = turns.get(key); if (turn?.state === "pending") Object.assign(turn, {state: "replied", answer}); },
    // A plain iMessage with no MAIRON <uuid> and no unique reply edge: the relay ties it to no turn.
    uncorrelatedReply(_text: string, _at: number) {},
    remove(key: string) { const turn = turns.get(key); if (turn) turn.state = "removed"; },
    freeze,
  };
}

// One client view, following AppConversation's refresh rules: every refresh reads, the newest
// complete read wins, and a failed or partial read keeps what is on screen.
function view() {
  const reads = new SnapshotReads();
  let entries: AppEntry[] = [], notice = "";
  const draft = {text: "half-written reply", target: id(1)};
  return {
    draft,
    get entries() { return entries; },
    get notice() { return notice; },
    begin: () => reads.begin(),
    async finish(read: number, pages: (cursor?: string) => unknown) {
      try {
        const snapshot = await collectAppHistory(REVISION, async (cursor) => pages(cursor), () => true);
        if (reads.accept(read)) { entries = snapshot; notice = ""; }
      } catch { if (entries.length) notice = "Couldn't refresh. Showing the last saved copy."; }
    },
    async refresh(source: ReturnType<typeof relay>) { await this.finish(this.begin(), source.freeze()); },
    row: (key: string) => entries.find(row => row.id === key),
    awaiting: () => entries.filter(row => row.state === "accepted" && row.answer === null).map(row => row.id),
  };
}

test("a stale view takes the newer snapshot whole on its next refresh and keeps older history and the draft", async () => {
  const source = relay();
  source.accept(id(1), 10, "older question"); source.correlatedAnswer(id(1), "older answer");
  source.accept(id(2), 20, "to be replaced");
  source.accept(id(3), 30, "Permission asks last week");
  const phone = view(), mac = view();
  await phone.refresh(source); await mac.refresh(source);

  // Newer authority: a new row, a confirmed removal with its replacement, and an exact answer.
  source.remove(id(2)); source.accept(id(4), 40, "replacement text");
  source.correlatedAnswer(id(3), "Two asks, both approved.");
  source.accept(id(5), 50, "sent from the Mac");
  // Nothing reaches an open view until its existing lifecycle reads again: open, resume, refresh or a mutation.
  assert.equal(phone.row(id(3))?.answer, null);
  for (const client of [phone, mac]) {
    await client.refresh(source);
    assert.equal(client.row(id(5))?.text, "sent from the Mac");
    assert.equal(client.row(id(4))?.text, "replacement text");
    assert.equal(client.row(id(2))?.state, "removed");
    assert.equal(client.row(id(2))?.text, undefined);
    assert.equal(client.row(id(3))?.answer, "Two asks, both approved.");
    assert.equal(client.row(id(1))?.answer, "older answer");
    assert.deepEqual(client.awaiting(), [id(4), id(5)]);
    assert.deepEqual(client.draft, {text: "half-written reply", target: id(1)});
    assert.equal(appRows(client.entries).length, 5);
  }
});

test("a ninth or ninetieth awaiting turn closes as soon as the relay answers it, with no cap", async () => {
  const source = relay();
  for (let n = 1; n <= 90; n++) source.accept(id(n), n, `ask ${n}`);
  const phone = view(), mac = view();
  await phone.refresh(source); await mac.refresh(source);
  assert.equal(phone.awaiting().length, 90);
  source.correlatedAnswer(id(1), "oldest answered"); source.correlatedAnswer(id(9), "ninth answered");
  for (const client of [phone, mac]) {
    await client.refresh(source);
    assert.equal(client.row(id(1))?.answer, "oldest answered");
    assert.equal(client.row(id(9))?.answer, "ninth answered");
    assert.equal(client.awaiting().length, 88);
  }
});

test("racing refreshes: a newer read is never dropped and an older one never lands over it", async () => {
  const source = relay();
  source.accept(id(1), 10, "question"); source.accept(id(2), 20, "gone soon");
  const phone = view();
  const early = phone.begin(), earlyPages = source.freeze();
  source.remove(id(2)); source.correlatedAnswer(id(1), "answer");
  const late = phone.begin(), latePages = source.freeze();
  // The newer read starts while the older one is still running, and lands first.
  await phone.finish(late, latePages);
  await phone.finish(early, earlyPages);
  assert.equal(phone.row(id(2))?.state, "removed");
  assert.equal(phone.row(id(1))?.answer, "answer");
  // Reverse order: the older one lands first, then the newer one still applies.
  const mac = view(), first = mac.begin(), second = mac.begin();
  await mac.finish(first, earlyPages);
  await mac.finish(second, latePages);
  assert.equal(mac.row(id(1))?.answer, "answer");
  // A duplicate delivery of an applied read changes nothing.
  await mac.finish(first, earlyPages);
  assert.equal(mac.row(id(2))?.state, "removed");
});

test("a partial or failed read never deletes rows that are missing from it", async () => {
  const source = relay();
  for (let n = 1; n <= 5; n++) source.accept(id(n), n * 10, `row ${n}`);
  const phone = view();
  await phone.refresh(source);
  assert.equal(phone.entries.length, 5);
  const pages = source.freeze();
  await phone.finish(phone.begin(), (cursor) => { if (cursor) throw new Error("connection dropped"); return pages(cursor); });
  assert.equal(phone.entries.length, 5);
  assert.match(phone.notice, /last saved copy/);
  // A snapshot that changes between pages is rejected as a unit, never stitched together.
  const before = source.freeze();
  source.remove(id(1)); const after = source.freeze();
  await assert.rejects(collectAppHistory(REVISION, async (cursor) => (cursor ? after : before)(cursor), () => true), AppHistoryChanged);
  assert.equal(phone.row(id(1))?.state, "accepted");
  await phone.refresh(source);
  assert.equal(phone.notice, "");
});

test("a plain reply with the same words right after the ask is never guessed as its answer", async () => {
  const source = relay();
  source.accept(id(1), 10, "Permission asks last week");
  source.accept(id(2), 11, "Permission asks last week");
  const phone = view(), mac = view();
  source.uncorrelatedReply("Permission asks last week: both approved", 12);
  await phone.refresh(source); await mac.refresh(source);
  for (const client of [phone, mac]) assert.deepEqual(client.awaiting(), [id(1), id(2)]);
});
