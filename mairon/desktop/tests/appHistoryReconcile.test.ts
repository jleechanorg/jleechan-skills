import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { AppHistoryChanged, STALE_COPY, SavedReads, appRows, applySavedOutcome, collectAppHistory, savedRefresh } from "../src/appHistory.ts";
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

type Pages = (cursor?: string) => unknown;

// One client view running AppConversation's own read path: savedRefresh for each read and
// applySavedOutcome for what lands, with the component's state reduced to plain fields.
function view() {
  const reads = new SavedReads();
  let entries: AppEntry[] = [], notice = "", phase: "loading" | "ready" | "offline" = "loading";
  const draft = {text: "half-written reply", target: id(1)};
  const set = {entries: (next: AppEntry[]) => { entries = next; }, phase: (next: "ready" | "offline") => { phase = next; },
    notice: (update: (current: string) => string) => { notice = update(notice); }};
  return {
    draft, reads,
    get entries() { return entries; },
    get notice() { return notice; },
    get phase() { return phase; },
    /** Starts a read now (its first page is requested at once) and applies it when it finishes. */
    start(pages: Pages, revision = REVISION) {
      return savedRefresh(reads, `instinct:${revision}`, revision, async (cursor) => pages(cursor), () => true,
        () => { entries = []; phase = "loading"; }).then(outcome => applySavedOutcome(outcome, set));
    },
    refresh(source: ReturnType<typeof relay>) { return this.start(source.freeze()); },
    /** A pairing or route change, deactivation or going offline: the screen is emptied. */
    invalidate() { reads.invalidate(true); entries = []; phase = "loading"; },
    row: (key: string) => entries.find(row => row.id === key),
    awaiting: () => entries.filter(row => row.state === "accepted" && row.answer === null).map(row => row.id),
  };
}

/** Pages that wait until the test lets the read finish or fail, and record the read's abort signal. */
function held(pages: Pages) {
  let release!: () => void, reject!: (error: Error) => void;
  const gate = new Promise<void>((resolve, fail) => { release = resolve; reject = fail; });
  gate.catch(() => {});
  return {
    pages: async (cursor?: string) => { await gate; return pages(cursor); },
    finish: () => release(),
    fail: () => reject(new Error("connection dropped")),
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
  const earlyPages = source.freeze();
  source.remove(id(2)); source.correlatedAnswer(id(1), "answer");
  const latePages = source.freeze();
  // The newer read starts while the older one is still running, and lands first.
  const phone = view(), early = held(earlyPages), late = held(latePages);
  const first = phone.start(early.pages), second = phone.start(late.pages);
  late.finish(); await second;
  early.finish(); await first;
  assert.equal(phone.row(id(2))?.state, "removed");
  assert.equal(phone.row(id(1))?.answer, "answer");
  // Reverse order: the older one lands first, then the newer one still applies.
  const mac = view(), a = held(earlyPages), b = held(latePages);
  const older = mac.start(a.pages), newer = mac.start(b.pages);
  a.finish(); await older;
  assert.equal(mac.row(id(2))?.state, "accepted");
  b.finish(); await newer;
  assert.equal(mac.row(id(1))?.answer, "answer");
  assert.equal(mac.row(id(2))?.state, "removed");
  assert.equal(mac.notice, "");
});

test("first load: A completes and the newer B fails, in either order, and A is shown with a stale note", async () => {
  const source = relay();
  source.accept(id(1), 10, "question"); source.correlatedAnswer(id(1), "answer");
  // B fails first, then A completes.
  const phone = view(), a = held(source.freeze()), b = held(source.freeze());
  const readA = phone.start(a.pages), readB = phone.start(b.pages);
  b.fail(); await readB;
  assert.equal(phone.phase, "loading", "B's failure waits for A instead of showing offline");
  a.finish(); await readA;
  assert.equal(phone.phase, "ready");
  assert.equal(phone.row(id(1))?.answer, "answer");
  assert.equal(phone.notice, STALE_COPY, "a newer refresh failed, so the copy may be out of date");
  // A completes first, then B fails.
  const mac = view(), c = held(source.freeze()), d = held(source.freeze());
  const readC = mac.start(c.pages), readD = mac.start(d.pages);
  c.finish(); await readC;
  assert.equal(mac.phase, "ready"); assert.equal(mac.notice, "");
  d.fail(); await readD;
  assert.equal(mac.phase, "ready");
  assert.equal(mac.row(id(1))?.answer, "answer");
  assert.equal(mac.notice, STALE_COPY);
  // Both fail: nothing is on screen, so the view says it needs a connection.
  const pad = view(), e = held(source.freeze()), f = held(source.freeze());
  const readE = pad.start(e.pages), readF = pad.start(f.pages);
  f.fail(); await readF;
  assert.equal(pad.phase, "loading");
  e.fail(); await readE;
  assert.equal(pad.phase, "offline");
  assert.equal(pad.entries.length, 0);
});

test("a stale complete read can't overwrite a newer complete one, and a later success clears the note", async () => {
  const source = relay();
  source.accept(id(1), 10, "question");
  const oldPages = source.freeze();
  source.correlatedAnswer(id(1), "answer");
  const phone = view(), older = held(oldPages), newer = held(source.freeze());
  const first = phone.start(older.pages), second = phone.start(newer.pages);
  newer.finish(); await second;
  older.finish(); await first;
  assert.equal(phone.row(id(1))?.answer, "answer", "the older snapshot did not land");
  // A newer read that fails leaves the newer snapshot, and the next good read clears the note.
  const failing = held(oldPages), retry = phone.start(failing.pages);
  failing.fail(); await retry;
  assert.equal(phone.notice, STALE_COPY);
  assert.equal(phone.row(id(1))?.answer, "answer");
  await phone.refresh(source);
  assert.equal(phone.notice, "");
});

test("another revision, a route change or unpairing: older reads can't land and no stale lane shows", async () => {
  const source = relay();
  source.accept(id(1), 10, "first destination");
  const phone = view();
  await phone.refresh(source);
  assert.equal(phone.entries.length, 1);
  // A read under the old revision is still open when the destination changes.
  const old = held(source.freeze()), oldRead = phone.start(old.pages);
  const NEXT = "s".repeat(64);
  const next = held(() => ({revision: NEXT, snapshot: "x", entries: [], next: null}));
  const nextRead = phone.start(next.pages, NEXT);
  assert.equal(phone.entries.length, 0, "the old destination's rows leave the screen at once");
  assert.equal(phone.phase, "loading");
  old.finish(); await oldRead;
  assert.equal(phone.entries.length, 0, "a read from the old revision never lands");
  next.fail(); await nextRead;
  assert.equal(phone.phase, "offline", "nothing from the old revision is kept as a fallback");
  // Invalidation (pairing or route change) stops open reads; the draft is untouched.
  await phone.refresh(source);
  const open = held(source.freeze()), pending = phone.start(open.pages);
  phone.invalidate();
  open.finish(); await pending;
  assert.equal(phone.entries.length, 0);
  assert.deepEqual(phone.draft, {text: "half-written reply", target: id(1)});
});

test("at most two reads are open: a third stops the newest open read and keeps the oldest", async () => {
  const reads = new SavedReads();
  const a = reads.begin("instinct:r"), b = reads.begin("instinct:r"), c = reads.begin("instinct:r");
  const empty = {revision: REVISION, snapshot: "read-c", entries: []};
  assert.equal(a.signal.aborted, false, "the oldest keeps going, so something always finishes");
  assert.equal(b.signal.aborted, true);
  assert.equal(c.signal.aborted, false);
  assert.deepEqual(reads.complete(b.read, empty), {kind: "none"}, "a stopped read can't land");
  assert.deepEqual(reads.complete(c.read, empty), {kind: "show", entries: [], stale: false});
  assert.equal(a.signal.aborted, true, "once a newer read lands, older open reads are let go");
  assert.deepEqual(reads.complete(a.read, empty), {kind: "none"});
});

test("only the newest complete snapshot is cached, and scope changes clear the cached copy", () => {
  const reads = new SavedReads(), scope = `instinct:${REVISION}`;
  const first = reads.begin(scope), firstSnapshot = {revision: REVISION, snapshot: "first", entries: []};
  assert.deepEqual(reads.complete(first.read, firstSnapshot), {kind: "show", entries: [], stale: false});
  assert.equal(reads.previous(scope, REVISION), firstSnapshot);

  const older = reads.begin(scope), newer = reads.begin(scope);
  const newestSnapshot = {revision: REVISION, snapshot: "newest", entries: []};
  assert.deepEqual(reads.complete(newer.read, newestSnapshot), {kind: "show", entries: [], stale: false});
  assert.deepEqual(reads.complete(older.read, firstSnapshot), {kind: "none"});
  assert.equal(reads.previous(scope, REVISION), newestSnapshot, "a stale completion can't replace the cached snapshot");

  reads.begin("another-destination");
  assert.equal(reads.previous(scope, REVISION), null, "a new destination clears the old snapshot");
});

test("a partial or failed read never deletes rows that are missing from it", async () => {
  const source = relay();
  for (let n = 1; n <= 5; n++) source.accept(id(n), n * 10, `row ${n}`);
  const phone = view();
  await phone.refresh(source);
  assert.equal(phone.entries.length, 5);
  // A new snapshot forces pagination instead of reusing the last complete read.
  source.correlatedAnswer(id(1), "new answer");
  const pages = source.freeze();
  await phone.start((cursor) => { if (cursor) throw new Error("connection dropped"); return pages(cursor); });
  assert.equal(phone.entries.length, 5);
  assert.equal(phone.row(id(1))?.answer, null);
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
