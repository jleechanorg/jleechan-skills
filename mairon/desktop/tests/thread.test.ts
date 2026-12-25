import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  emptyThread,
  mergeThread,
  parseThreadPage,
  reactionChips,
  threadList,
  orderVisibleThreadRows,
  trackLabel,
  uncoveredTurns,
} from "../src/chatState.ts";
import type { ChatTurn, ThreadItem, ThreadPage } from "../src/chatState.ts";

const golden = JSON.parse(
  readFileSync(new URL("./fixtures/thread_page.json", import.meta.url), "utf8"),
);
const guids = (items: ThreadItem[]) => items.map((item) => item.guid);

// Fake relay: rows have a rowid; page size varies per store.
function relay(rows: ThreadItem[], size: number) {
  const byRow = rows.map((item, index) => ({ item, rowid: index + 1 }));
  const page = (picked: typeof byRow, more: boolean, earlier: boolean): ThreadPage =>
    parseThreadPage({
      items: picked.map((row) => row.item),
      next_after: "v3:" + (picked.at(-1)?.rowid ?? 0) + ":0",
      prev_before: picked.length ? "v3:" + picked[0].rowid + ":0" : null,
      has_earlier: earlier,
      has_more: more,
      epoch: "e".repeat(64),
      server_time: 1,
    });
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
      return page(older.slice(-size), false, older.length > size);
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
  assert.throws(bad({ items: [{ ...golden.items[0], turn: { id: "turn-a", state: ["uncertain"], answers: null } }] }));
  assert.throws(bad({ items: [{ ...golden.items[0], turn: { id: "turn-a", state: "unknown", answers: null } }] }));
  assert.doesNotThrow(bad({ items: [{ ...golden.items[0], turn: { id: "turn-a", state: "pending", answers: null } }] }));
  assert.doesNotThrow(bad({ items: [{ ...golden.items[0], turn: { id: null, state: "replied", answers: "turn-a" } }] }));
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
  assert.equal(after[0].text, undefined);
});

test("only a live Instinct answer with a tracking id gets a Tracked caption", () => {
  const base = {
    ts: 1, from_me: false, text: "Opened the draft PR.", reply_to: null, reactions: [],
    attachments: [], edited: false, retracted: false, origin: "external",
    turn: { id: null, state: "replied", answers: "t1" },
  };
  const page = parseThreadPage({
    items: [
      { ...base, guid: "tracked", track: "bd-abc1" },
      { ...base, guid: "none", track: "none" },
      { ...base, guid: "untracked" },
      { ...base, guid: "unsent", track: "bd-abc1", retracted: true, text: null },
      { ...base, guid: "malformed", track: "not an id!" },
      { ...base, guid: "turn-row", from_me: true, origin: "mairon", track: "bd-abc1",
        turn: { id: "t1", state: "replied", answers: null } },
      { ...base, guid: "outgoing-answer-field", from_me: true, track: "bd-abc1" },
    ],
    next_after: "v3:6:0", prev_before: "v3:1:0", has_earlier: false, has_more: false,
    epoch: "e".repeat(64), server_time: 1,
  });
  assert.deepEqual(
    page.items.map((item) => [item.guid, trackLabel(item)]),
    [["tracked", "Tracked bd-abc1"], ["none", ""], ["untracked", ""], ["unsent", ""],
     ["malformed", ""], ["turn-row", ""], ["outgoing-answer-field", ""]],
  );
  const restored = mergeThread(emptyThread(), page, "newest");
  assert.equal(trackLabel(restored.items["g:tracked"]), "Tracked bd-abc1");
});


test("visible relay and unresolved local rows are chronologically interleaved without dropping either", () => {
  const item = (guid: string, ts: number) => ({ guid, ts } as Parameters<typeof orderVisibleThreadRows>[0][number]);
  const turn = (id: string, createdAt: number) => ({ id, createdAt } as Parameters<typeof orderVisibleThreadRows>[1][number]);
  const relay = [item("older", 10), item("tied", 20), item("later", 40)];
  const local = [turn("first", 15), turn("also-tied", 20), turn("last", 80)];
  const rows = orderVisibleThreadRows(relay, local);
  assert.deepEqual(rows.map(row => row.kind === "relay" ? row.item.guid : row.turn.id),
    ["older", "first", "tied", "also-tied", "later", "last"]);
  assert.equal(rows[1].kind === "local" && rows[1].turn, local[0]);
  assert.equal(rows[4].kind === "relay" && rows[4].item, relay[2]);
});

// A relay page with stale:true is HTTP 200 but not verified: the relay stopped at a row it could
// not read. It must not count as a sync, and its cursor must not be acknowledged.
const T0 = golden.server_time;
const FIRST = golden.next_after;
const staleEnvelope = (extra: object = {}) =>
  parseThreadPage({ ...golden, items: [], stale: true, server_time: T0 + 10_000, ...extra });

test("stale:true is parsed, and an absent stale or reset flag reads as false", () => {
  assert.equal(staleEnvelope().stale, true);
  const plain = parseThreadPage(golden);
  assert.equal(plain.stale, false);
  assert.equal(plain.reset, false);
  assert.equal(parseThreadPage({ ...golden, reset: true }).reset, true);
});

test("a stale after-page keeps the verified time, acknowledged cursor and cached rows", () => {
  const cached = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  assert.equal(cached.syncedAt, T0);
  assert.equal(cached.after, FIRST);
  const held = mergeThread(cached, staleEnvelope(), "after");
  assert.equal(held.syncedAt, T0);
  assert.equal(held.after, FIRST);
  assert.equal(held.epoch, cached.epoch);
  assert.deepEqual(threadList(held), threadList(cached));
  // A stale page that also carries a readable row and a later cursor: the row is kept, the
  // cursor is not acknowledged, so the retry with the same cursor redelivers it once.
  const late = item(900, { ts: T0 + 5_000 });
  const partial = staleEnvelope({ items: [late], next_after: "v3:42:0a1b" });
  let state = mergeThread(held, partial, "after");
  assert.equal(state.after, FIRST);
  assert.equal(state.syncedAt, T0);
  state = mergeThread(state, partial, "after");
  assert.equal(threadList(state).filter((entry) => entry.guid === late.guid).length, 1);
  assert.equal(threadList(state).length, golden.items.length + 1);
});

test("a stale newest page does not set a first cursor or a verified time", () => {
  const state = mergeThread(emptyThread(), parseThreadPage({ ...golden, stale: true }), "newest");
  assert.equal(state.after, null);
  assert.equal(state.syncedAt, 0);
  assert.equal(threadList(state).length, golden.items.length);
});

test("a fresh page after a stale one resumes from the held cursor without duplicates", () => {
  let state = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  state = mergeThread(state, staleEnvelope(), "after");
  state = mergeThread(state, staleEnvelope(), "after");
  const recovered = item(901, { ts: T0 + 20_000 });
  const fresh = parseThreadPage({
    ...golden, items: [golden.items[0], recovered], next_after: "v3:42:0a1b", server_time: T0 + 20_000,
  });
  assert.equal(fresh.stale, false);
  state = mergeThread(state, fresh, "after");
  assert.equal(state.after, "v3:42:0a1b");
  assert.equal(state.syncedAt, T0 + 20_000);
  assert.equal(new Set(guids(threadList(state))).size, threadList(state).length);
  assert.equal(threadList(state).length, golden.items.length + 1);
});

test("a malformed stale or reset flag fails closed, and a stale page from another chat drops the cache", () => {
  assert.throws(() => parseThreadPage({ ...golden, stale: "true" }));
  assert.throws(() => parseThreadPage({ ...golden, stale: 1 }));
  assert.throws(() => parseThreadPage({ ...golden, stale: null }));
  assert.throws(() => parseThreadPage({ ...golden, reset: "false" }));
  assert.throws(() => parseThreadPage({ ...golden, stale: true, next_after: "" }));
  assert.throws(() => parseThreadPage({ ...golden, stale: true, epoch: "a\u0000b" }));
  const cached = mergeThread(emptyThread(), parseThreadPage(golden), "newest");
  const other = staleEnvelope({ epoch: "f".repeat(64), items: [golden.items[0]] });
  const state = mergeThread(cached, other, "after");
  assert.equal(state.epoch, "f".repeat(64));
  assert.equal(threadList(state).length, 0);
  assert.equal(state.after, null);
  assert.equal(state.syncedAt, 0);
});
