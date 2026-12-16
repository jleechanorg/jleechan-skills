import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  clearComposerLane,
  emptyThread,
  invalidateThreadCache,
  isVerifiedPairingChange,
  loadThread,
  mergeThread,
  parseThreadPage,
  reactionChips,
  saveThread,
  threadList,
  turnMatchesRevision,
  turnsForRevision,
  uncoveredTurns,
} from "../src/chatState.ts";
import type { ChatTurn, ThreadItem, ThreadMode, ThreadPage } from "../src/chatState.ts";

const golden = JSON.parse(
  readFileSync(new URL("./fixtures/thread_page.json", import.meta.url), "utf8"),
);
const guids = (items: ThreadItem[]) => items.map((item) => item.guid);

// Fake relay: rows have a rowid; page size varies per store.
function relay(rows: ThreadItem[], size: number) {
  const byRow = rows.map((item, index) => ({ item, rowid: index + 1 }));
  const page = (picked: typeof byRow, more: boolean, earlier: boolean, mode: ThreadMode = "newest"): ThreadPage =>
    parseThreadPage({
      items: picked.map((row) => row.item),
      next_after: mode === "before" ? null : "v3:" + (picked.at(-1)?.rowid ?? 0) + ":0",
      prev_before: picked.length ? "v3:" + picked[0].rowid + ":0" : null,
      has_earlier: earlier,
      has_more: more,
      epoch: "e".repeat(64),
      server_time: 1,
    }, mode);
  const rowid = (cursor: string) => Number(cursor.split(":")[1]);
  return {
    newest: () => {
      const picked = byRow.slice(-size);
      return page(picked, false, picked.length < byRow.length);
    },
    after: (cursor: string) => {
      const rest = byRow.filter((row) => row.rowid > rowid(cursor));
      return page(rest.slice(0, size), rest.length > size, false);
    },
    before: (cursor: string) => {
      const older = byRow.filter((row) => row.rowid < rowid(cursor));
      return page(older.slice(-size), false, older.length > size, "before");
    },
  };
}
function item(n: number, extra: Partial<ThreadItem> = {}): ThreadItem {
  return {
    guid: "g" + String(n).padStart(4, "0"),
    ts: 1_700_000_000_000 + (n % 7) * 1000, // ties and out-of-order stamps
    from_me: n % 2 === 0,
    text: "message " + n,
    reply_to: null,
    reactions: [],
    attachments: [],
    edited: false,
    retracted: false,
    origin: "external",
    turn: null,
    ...extra,
  };
}
function drain(store = emptyThread(), source: ReturnType<typeof relay>) {
  let state = mergeThread(store, source.newest(), "newest");
  while (state.hasEarlier && state.before) {
    state = mergeThread(state, source.before(state.before), "before");
  }
  return state;
}

test("golden page parses and renders in (ts, guid) order with no tapback items", () => {
  const state = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  const list = threadList(state);
  assert.equal(list.length, golden.items.length);
  assert.deepEqual(
    list.map((entry) => entry.ts),
    [...list.map((entry) => entry.ts)].sort((a, b) => a - b),
  );
  const phone = list.find((entry) => entry.guid === "g-phone-1")!;
  assert.equal(phone.from_me, true);
  assert.equal(phone.origin, "external");
  assert.deepEqual(reactionChips(phone), [{ emoji: "❤️", count: 2, mine: true }]);
  assert.equal(list.find((entry) => entry.guid === "g-unsent-1")!.text, null);
});

test("two stores with different page sizes produce identical full items", () => {
  const rows = Array.from({ length: 450 }, (_, n) => item(n));
  const small = drain(emptyThread(), relay(rows, 37));
  const large = drain(emptyThread(), relay(rows, 200));
  assert.equal(threadList(small).length, 450);
  assert.deepEqual(threadList(small), threadList(large));
});

test("before paging from the newest page reaches the oldest with no gap or repeat", () => {
  const rows = Array.from({ length: 450 }, (_, n) => item(n));
  const state = drain(emptyThread(), relay(rows, 100));
  assert.equal(state.hasEarlier, false);
  assert.deepEqual(
    guids(threadList(state)).sort(),
    rows.map((row) => row.guid).sort(),
  );
});

test("after pages loop while has_more and deliver a late edit and late row", () => {
  const rows = Array.from({ length: 30 }, (_, n) => item(n));
  let state = mergeThread(emptyThread(), relay(rows, 10).newest(), "newest");
  const grown = [
    ...rows.map((row) => (row.guid === "g0002" ? { ...row, text: "edited", edited: true } : row)),
    item(30, { ts: 1 }), // late row, older timestamp
    item(31),
  ];
  const source = relay(grown, 1);
  // The fake keys rows by index, so the edited old row is re-delivered via has_more paging.
  let guard = 0;
  state = { ...state, after: "v3:0:0" };
  let page = source.after(state.after!);
  state = mergeThread(state, page, "after");
  while (page.has_more && guard++ < 100) {
    page = source.after(state.after!);
    state = mergeThread(state, page, "after");
  }
  const list = threadList(state);
  assert.equal(list.find((entry) => entry.guid === "g0002")!.text, "edited");
  assert.equal(list[0].guid, "g0030"); // slotted by timestamp, not arrival
  assert.equal(list.length, 32);
});

test("restart converges: cached state caught up equals a fresh store", () => {
  const rows = Array.from({ length: 60 }, (_, n) => item(n));
  const first = relay(rows.slice(0, 40), 15);
  let cached = drain(emptyThread(), first);
  cached = JSON.parse(JSON.stringify(cached)); // survives storage
  const all = relay(rows, 15);
  let page = all.after(cached.after!);
  cached = mergeThread(cached, page, "after");
  while (page.has_more) {
    page = all.after(cached.after!);
    cached = mergeThread(cached, page, "after");
  }
  const fresh = drain(emptyThread(), all);
  assert.deepEqual(guids(threadList(cached)), guids(threadList(fresh)));
  assert.equal(new Set(guids(threadList(cached))).size, 60);
});

test("fresh head replaces a disconnected cached tail and preserves same-epoch tombstones", () => {
  const parent = { ...item(1), guid: "retired-parent", text: "private old text" };
  const child = { ...item(2), guid: "child", reply_to: { guid: parent.guid, excerpt: parent.text } };
  const disconnected = item(3, { guid: "cached-tail" });
  const makePage = (items: ThreadItem[], before: string | null, after: string, earlier: boolean) =>
    parseThreadPage({ ...golden, items, prev_before: before, next_after: after, has_earlier: earlier });
  let state = mergeThread(emptyThread(), makePage([parent, child, disconnected], "v3:10:0", "v3:20:0", true), "newest");
  state = mergeThread(state, makePage([{ ...parent, text: null, retracted: true }], "v3:10:0", "v3:20:0", true), "after");
  const newest = makePage([
    parent,
    { ...child, reply_to: { guid: parent.guid, excerpt: parent.text } },
    item(4, { guid: "fresh-head" }),
  ], "v3:30:0", "v3:40:0", true);
  state = mergeThread(state, newest, "newest", { replace: true });
  const rows = threadList(state);
  assert.deepEqual(new Set(guids(rows)), new Set(["child", "fresh-head"]));
  assert.equal(rows.find((row) => row.guid === "child")?.reply_to?.excerpt, null);
  assert.equal(state.before, "v3:30:0");
  assert.equal(state.after, "v3:40:0");
  assert.equal(state.hasEarlier, true);
  assert.equal(state.retractedGUIDs?.includes(parent.guid), true);
});

test("backward and forward pages advance independent edges and only forward reads update freshness", () => {
  const initial = parseThreadPage({ ...golden, server_time: 10 });
  let state = mergeThread(emptyThread(), initial, "newest");
  const forward = parseThreadPage({ ...golden, items: [item(40)], next_after: "after-2", prev_before: "before-1", server_time: 20 });
  state = mergeThread(state, forward, "after");
  const after = state.after;
  const before = state.before;
  const syncedAt = state.syncedAt;
  const earlier = parseThreadPage({ ...golden, items: [item(1)], next_after: null, prev_before: "before-2", server_time: 30 }, "before");
  state = mergeThread(state, earlier, "before");
  assert.equal(state.after, after);
  assert.notEqual(state.before, before);
  assert.equal(state.syncedAt, syncedAt);
  assert.equal(threadList(state).length, initial.items.length + 2);
});

test("reset pages replace a same-epoch window and stale pages preserve last complete freshness", () => {
  const initial = parseThreadPage({ ...golden, server_time: 10 });
  let state = mergeThread(emptyThread(), initial, "newest");
  state = { ...state, items: { ...state.items, "g:disconnected-cache": item(88, { guid: "disconnected-cache" }) } };
  const reset = parseThreadPage({
    ...golden,
    items: [item(89, { guid: "reset-head" })],
    next_after: "after-reset",
    prev_before: "before-reset",
    has_earlier: true,
    reset: true,
    server_time: 20,
  }, "after");
  assert.equal(reset.reset, true);
  assert.equal(reset.stale, false);
  state = mergeThread(state, reset, "newest", { replace: true });
  assert.deepEqual(guids(threadList(state)), ["reset-head"]);
  assert.equal(state.after, "after-reset");
  assert.equal(state.before, "before-reset");
  const syncedAt = state.syncedAt;
  const stale = parseThreadPage({ ...golden, items: [item(90, { guid: "partial" })], next_after: "partial-cursor", stale: true, server_time: 30 }, "after");
  state = mergeThread(state, stale, "after", { stale: stale.stale });
  assert.deepEqual(new Set(guids(threadList(state))), new Set(["partial", "reset-head"]));
  assert.equal(state.after, "after-reset");
  assert.equal(state.syncedAt, syncedAt);
  assert.throws(() => parseThreadPage({ ...golden, reset: "yes" }));
  assert.equal(parseThreadPage({ ...golden, reset: true }, "before").reset, true);
});

test("invalidation marker keeps old transcript hidden when removing storage fails", () => {
  const priorLocal = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const priorSession = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  const data = new Map<string, string>();
  const storage = {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => { data.set(key, value); },
    removeItem: (key: string) => {
      if (key === "mairon.desktop.thread.v1") throw new Error("synthetic storage removal failure");
      data.delete(key);
    },
  };
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: storage });
  try {
    const trusted = { ...mergeThread(emptyThread(), parseThreadPage(golden), "newest"), scope: "pairing-a" };
    assert.equal(saveThread(trusted), true);
    invalidateThreadCache({ scope: "pairing-a", retractedGUIDs: ["retired-guid"] });
    const restored = loadThread();
    assert.equal(restored.invalidated, true);
    assert.equal(restored.scope, "pairing-a");
    assert.deepEqual(restored.retractedGUIDs, ["retired-guid"]);
    assert.equal(Object.keys(restored.items).length, 0);
    assert.equal(data.has("mairon.desktop.thread.v1"), true, "the synthetic remove failure leaves old bytes in storage");
  } finally {
    if (priorLocal) Object.defineProperty(globalThis, "localStorage", priorLocal);
    else delete (globalThis as { localStorage?: unknown }).localStorage;
    if (priorSession) Object.defineProperty(globalThis, "sessionStorage", priorSession);
    else delete (globalThis as { sessionStorage?: unknown }).sessionStorage;
  }
});

test("a placeholder turn is replaced in place by the real row, keyed by turn id", () => {
  const turn = golden.items.at(-1);
  let state = mergeThread(emptyThread(), parseThreadPage({ ...golden, items: [turn] }), "newest");
  assert.equal(threadList(state).length, 1);
  const real = { ...turn, guid: "g-real-2", ts: turn.ts + 5 };
  state = mergeThread(state, parseThreadPage({ ...golden, items: [real] }), "after");
  assert.deepEqual(guids(threadList(state)), ["g-real-2"]);
});

test("the same guid delivered twice is one item, and a turn row and its answer stay two", () => {
  const page = parseThreadPage(golden);
  let state = mergeThread(emptyThread(), page, "newest");
  state = mergeThread(state, page, "after");
  assert.equal(threadList(state).length, golden.items.length);
  const turnId = golden.items[1].turn.id;
  const ids = threadList(state).filter((entry) => entry.turn?.id === turnId || entry.turn?.answers === turnId);
  assert.deepEqual(guids(ids), ["g-turn-1", "g-reply-1"]);
});

test("an epoch change drops the cache and an incremental page forces a newest reload", () => {
  let state = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  const other = parseThreadPage({ ...golden, epoch: "f".repeat(64), items: [golden.items[0]] });
  state = mergeThread(state, other, "after");
  assert.equal(state.epoch, "f".repeat(64));
  assert.equal(threadList(state).length, 0);
  assert.equal(state.after, null);
  state = mergeThread(state, other, "newest");
  assert.equal(threadList(state).length, 1);
});

test("an edit and an unsend replace the item and a retracted item has no text", () => {
  let state = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  const changed = {
    ...golden.items[0],
    text: "Morning. Did the nightly finish?",
    edited: true,
  };
  const unsent = { ...golden.items[3], text: null, retracted: true };
  state = mergeThread(state, parseThreadPage({ ...golden, items: [changed, unsent] }), "after");
  const list = threadList(state);
  assert.equal(list.find((entry) => entry.guid === "g-ext-1")!.edited, true);
  assert.equal(list.find((entry) => entry.guid === "g-phone-1")!.text, null);
});

test("relay overlap tombstone clears only its exact native quote in loaded disk cache", () => {
  const raw = JSON.parse(readFileSync(new URL("../../../tests/fixtures/native_quote_retraction.json", import.meta.url), "utf8"));
  let state = mergeThread(emptyThread(), parseThreadPage(raw.initial), "newest");
  state = mergeThread(state, parseThreadPage({ ...raw.initial, items: raw.retraction.items }), "before");
  const staleItems = raw.initial.items.map((row: ThreadItem) => row.guid === "other" ? { ...row, text: "stale other" } : row);
  state = mergeThread(state, parseThreadPage({ ...raw.initial, items: staleItems }), "before");
  const text = JSON.stringify(state);
  assert.equal(text.includes("One time parent"), false);
  const restored = JSON.parse(text);
  const rows = threadList(restored);
  assert.equal(rows.find((row) => row.guid === "parent")?.retracted, true);
  assert.equal(rows.find((row) => row.guid === "child")?.reply_to?.excerpt, null);
  assert.equal(rows.find((row) => row.guid === "other")?.text, "Separate parent");
  assert.equal(rows.find((row) => row.guid === "other-child")?.reply_to?.excerpt, "Separate parent");
});

test("incremental native retraction scrubs cached quotes and survives reload and late pages", () => {
  const parent = { ...item(1), guid: "exact-parent", text: "deleted fixture text" };
  const twin = { ...item(2), guid: "twin", text: parent.text };
  const child = { ...item(3), guid: "child", reply_to: { guid: parent.guid, excerpt: parent.text } };
  const unrelated = { ...item(4), guid: "unrelated", reply_to: { guid: twin.guid, excerpt: "kept excerpt" } };
  const makePage = (items: ThreadItem[]) => parseThreadPage({ ...golden, items });
  let state = mergeThread(emptyThread(), makePage([parent, twin, child, unrelated]), "newest");
  state = mergeThread(state, makePage([{ ...parent, retracted: true, text: null }]), "after");
  function check() {
    const rows = threadList(state);
    assert.equal(rows.find((row) => row.guid === child.guid)?.reply_to?.guid, parent.guid);
    assert.equal(rows.find((row) => row.guid === child.guid)?.reply_to?.excerpt, null);
    assert.equal(rows.find((row) => row.guid === unrelated.guid)?.reply_to?.excerpt, "kept excerpt");
    assert.equal(rows.find((row) => row.guid === twin.guid)?.text, parent.text);
    assert.equal(rows.find((row) => row.guid === parent.guid)?.retracted, true);
  }
  check();
  state = JSON.parse(JSON.stringify(state));
  state = mergeThread(state, makePage([parent, child]), "before");
  check();
  state = mergeThread(state, makePage([parent, child]), "after");
  check();
});

test("local turns are hidden only once a thread item carries their turn id", () => {
  const turn = (id: string, state: ChatTurn["state"]): ChatTurn => ({
    id, lane: "instinct", text: "x", state, createdAt: 1_765_738_860_000,
  });
  const state = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  const shown = uncoveredTurns(
    [
      turn("11111111-1111-4111-8111-111111111111", "replied"),
      turn("33333333-3333-4333-8333-333333333333", "queued"),
      turn("44444444-4444-4444-8444-444444444444", "pending"),
    ],
    state,
  );
  assert.deepEqual(shown.map((entry) => entry.state), ["queued", "pending"]);
});

test("a page that breaks the contract is rejected", () => {
  const bad = (change: object) => () => parseThreadPage({ ...golden, ...change });
  assert.throws(bad({ items: [golden.items[0], golden.items[0]] }));
  assert.throws(bad({ items: Array.from({ length: 201 }, (_, n) => item(n)) }));
  assert.throws(bad({ items: [{ ...golden.items[0], ts: -1 }] }));
  assert.throws(bad({ items: [{ ...golden.items[0], guid: "a\u0000b" }] }));
  assert.throws(bad({ items: [{ ...golden.items[0], text: "x".repeat(65537) }] }));
  assert.throws(bad({ epoch: "" }));
  assert.throws(bad({ has_more: "yes" }));
  assert.doesNotThrow(
    bad({ items: [{ ...golden.items[1], reactions: [{ type: "novel", emoji: "?", from_me: false, ts: 1 }] }] }),
  );
});

test("the desktop parser accepts the relay's own golden thread page", () => {
  // tests/fixtures/thread_page_golden.json is pinned by tests/test_mairon_thread.py against
  // scripts/mairon_thread.py; answer rows there carry turn.id null.
  const relayPage = JSON.parse(
    readFileSync(new URL("../../../tests/fixtures/thread_page_golden.json", import.meta.url), "utf8"),
  );
  const page = parseThreadPage(relayPage);
  const answer = page.items.find((item) => item.turn?.answers);
  assert.ok(answer, "golden page has an answer row");
  assert.equal(answer.turn?.id, null);
  const sent = page.items.find((item) => item.turn && !item.turn.answers);
  assert.equal(typeof sent?.turn?.id, "string");
});

test("older relay page accepts a null forward cursor and a backward cursor", () => {
  const page = parseThreadPage({
    ...golden,
    next_after: null,
    prev_before: "v3:5:0",
    has_earlier: true,
  }, "before");
  assert.equal(page.next_after, null);
  assert.equal(page.prev_before, "v3:5:0");
  assert.equal(page.has_earlier, true);
});

test("before pages accept legacy forward cursors and validate the older edge", () => {
  const legacy = parseThreadPage({ ...golden, next_after: "legacy-forward", prev_before: "v3:5:0", has_earlier: true }, "before");
  assert.equal(legacy.next_after, "legacy-forward");
  assert.throws(() => parseThreadPage({ ...golden, next_after: null }, "newest"));
  assert.throws(() => parseThreadPage({ ...golden, prev_before: null, has_earlier: true }, "before"));
  assert.throws(() => parseThreadPage({ ...golden, prev_before: "bad\u0000cursor", has_earlier: true }, "before"));
  assert.throws(() => parseThreadPage({ ...golden, items: [golden.items[0], golden.items[0]], next_after: null }, "before"));
  assert.doesNotThrow(() => parseThreadPage({ ...golden, items: [], next_after: null, prev_before: null, has_earlier: false }, "before"));
});

test("only a verified pairing change clears the composer and hides old revision turns", () => {
  const composer = {
    drafts: {
      instinct: { text: "same pairing draft", replyTo: { lane: "instinct", kind: "reply_id" as const, id: "old-target", text: "old excerpt", revision: "rev-a" } },
      mac: { text: "other lane draft" },
    },
    quotes: {
      instinct: { lane: "instinct", kind: "reply_id" as const, id: "old-target", text: "old excerpt", revision: "rev-a" },
      mac: null,
    },
  };
  assert.equal(isVerifiedPairingChange(null, "rev-a"), false, "first pairing discovery keeps the draft");
  assert.equal(isVerifiedPairingChange("legacy-instinct:old", "rev-a"), false, "a legacy scope is not verified identity");
  assert.equal(isVerifiedPairingChange("rev-a", "rev-a"), false, "reload of the same pairing keeps the draft");
  assert.equal(isVerifiedPairingChange("rev-a", "rev-b"), true);
  assert.deepEqual(clearComposerLane(composer, "instinct"), {
    drafts: { mac: { text: "other lane draft" } },
    quotes: { mac: null },
  });

  const oldPending: ChatTurn = { id: "pending-old", lane: "instinct", text: "old pairing send", state: "uncertain", createdAt: 1, revision: "rev-a" };
  const current: ChatTurn = { id: "new", lane: "instinct", text: "current pairing", state: "queued", createdAt: 2, revision: "rev-b" };
  assert.deepEqual(turnsForRevision([oldPending, current], "rev-b"), [current]);
  assert.equal(turnMatchesRevision(oldPending, "rev-b"), false);
  assert.equal(oldPending.state, "uncertain", "the old uncertain ID remains available under its original revision");
});

test("app history orders exact ids, keeps an orphan, and caps visual indentation", async () => {
  const { appRows } = await import("../src/appHistory.ts");
  const row = (n: number, parent?: number) => ({id: String(n), accepted_at: n,
    parent_id: parent === undefined ? null : String(parent), parent_kind: parent === undefined ? null : "reply_id" as const,
    state: "accepted" as const, text: "Same text", answer: null});
  const rows = appRows([row(1, 6), row(7), row(5, 4), row(4, 3), row(3, 2), row(2, 8), row(6)]);
  assert.deepEqual(rows.map((x) => x.entry.id), ["2", "3", "4", "5", "6", "1", "7"]);
  assert.deepEqual(rows.map((x) => x.depth), [0, 1, 2, 3, 0, 1, 0]);
  assert.equal(rows[0].unavailableParent, true);
});

test("app history rejects an intervening deletion or superseded same-origin read", async () => {
  const { collectAppHistory, AppHistoryChanged } = await import("../src/appHistory.ts");
  const entry = {id: "00000000-0000-0000-0000-000000000001", accepted_at: 1, parent_id: null,
    parent_kind: null, state: "accepted", text: "MAIRON fabricated header", answer: null};
  const rev = "test-revision";
  const first = {revision: rev, snapshot: "a", entries: [entry], next: "cursor-1"};
  await assert.rejects(collectAppHistory(rev, async (cursor) => cursor ? {...first, snapshot: "b", next: null} : first,
    () => true), AppHistoryChanged);
  let current = true;
  await assert.rejects(collectAppHistory(rev, async (cursor) => {
    if (cursor) current = false;
    return cursor ? {...first, entries: [], next: null} : first;
  }, () => current), AppHistoryChanged);
  const after = await collectAppHistory(rev, async () => ({...first, entries: [{...entry, text: undefined,
    answer: undefined, state: "removed"}], next: null}), () => true);
  assert.equal(after.entries[0].text, undefined);
});

test("app history reuses an unchanged snapshot and fetches changed or re-paired pages", async () => {
  const { collectAppHistory } = await import("../src/appHistory.ts");
  const entry = (id: string, text: string) => ({id, accepted_at: 1, parent_id: null, parent_kind: null,
    state: "accepted" as const, text, answer: null});
  const rev = "test-revision";
  const page1 = {revision: rev, snapshot: "same", entries: [entry("00000000-0000-0000-0000-000000000001", "one")],
    next: "cursor-1"};
  const page2 = {...page1, entries: [entry("00000000-0000-0000-0000-000000000002", "two")], next: null};
  let calls = 0;
  const original = await collectAppHistory(rev, async (cursor) => { calls++; return cursor ? page2 : page1; }, () => true);
  assert.equal(calls, 2);
  calls = 0;
  const unchanged = await collectAppHistory(rev, async () => { calls++; return page1; }, () => true, original);
  assert.equal(calls, 1);
  assert.equal(unchanged, original);

  const changed1 = {...page1, snapshot: "changed", entries: [entry("00000000-0000-0000-0000-000000000001", "updated")]};
  const changed2 = {...page2, snapshot: "changed"};
  calls = 0;
  const changed = await collectAppHistory(rev, async (cursor) => { calls++; return cursor ? changed2 : changed1; },
    () => true, original);
  assert.equal(calls, 2);
  assert.equal(changed.entries[0].text, "updated");

  const otherRevision = "re-paired-revision";
  const paired1 = {...page1, revision: otherRevision};
  const paired2 = {...page2, revision: otherRevision};
  calls = 0;
  const paired = await collectAppHistory(otherRevision, async (cursor) => { calls++; return cursor ? paired2 : paired1; },
    () => true, original);
  assert.equal(calls, 2);
  assert.equal(paired.revision, otherRevision);
});
