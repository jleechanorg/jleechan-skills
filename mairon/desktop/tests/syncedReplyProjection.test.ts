import assert from "node:assert/strict";
import { test } from "node:test";
import { parseThreadPage } from "../src/chatState.ts";
import { projectSyncedReplies } from "../src/syncedReplyReadback.ts";

const parent = "00000000-0000-4000-8000-000000000001";
const child = "00000000-0000-4000-8000-000000000002";
const other = "00000000-0000-4000-8000-000000000003";
const scope = { lane: "instinct", account: "fixture-account", conversation: "fixture-thread",
  epoch: "epoch-a", revision: "f".repeat(64), pairingGeneration: "pair-a", provenanceBinding: "a".repeat(64) } as const;
const receipt = { scope, request: "newest-2", mode: "newest" as const, transcriptContract: "scope-receipts-v1" };
const edge = { child_id: child, parent_id: parent, parent_kind: "reply_id" };
const row = (guid: string, id: string, answers: string | null, ts: number) => ({
  guid, ts, from_me: !answers, text: "synthetic text", origin: answers ? "external" : "mairon", retracted: false,
  // A physical quote is deliberately unrelated and must never become the app target.
  reply_to: { guid: "native-unrelated", excerpt: "unrelated" },
  turn: { id: answers ? null : id, answers, state: "replied" },
});
const parentRow = row("row-parent", parent, parent, 1);
const childRow = row("row-child", child, null, 3);
const otherRow = row("row-other", other, null, 2);
const parentMessageRow = row("row-parent-message", parent, null, 4);
const childReplyRow = row("row-child-reply", child, child, 5);
const proof = (guid: string, turnId: string, kind: "message_id" | "reply_id") => ({
  guid, turnId, kind, id: kind === "reply_id" ? turnId + ":reply" : turnId,
  scope, request: receipt.request,
});
const bindings = [proof("row-parent", parent, "reply_id"), proof("row-child", child, "message_id"),
  proof("row-other", other, "message_id"), proof("row-parent-message", parent, "message_id"),
  proof("row-child-reply", child, "reply_id")];
function page(items = [parentRow, otherRow, childRow], edges: unknown[] = [edge]) {
  return JSON.parse(JSON.stringify({ items, next_after: "cursor", prev_before: null, has_earlier: false,
    has_more: false, stale: false, reset: false, epoch: scope.epoch,
    app_reply_links: { revision: scope.revision, edges,
      issued: [{ logical_id: parent, kind: "reply_id", id: parent + ":reply" },
        { logical_id: child, kind: "message_id", id: child },
        { logical_id: other, kind: "message_id", id: other },
        { logical_id: parent, kind: "message_id", id: parent },
        { logical_id: child, kind: "reply_id", id: child + ":reply" }] },
    transcript_proof: {
      contract: "scope-receipts-v1",
      scope: { binding: scope.provenanceBinding, destination: "instinct", epoch: scope.epoch },
      same_row_receipts: [
        { direction: "in", logical_id: parent, canonical_guid: "row-parent", receipt: "b".repeat(64) },
        { direction: "out", logical_id: child, canonical_guid: "row-child", receipt: "c".repeat(64) },
        { direction: "out", logical_id: other, canonical_guid: "row-other", receipt: "d".repeat(64) },
        { direction: "out", logical_id: parent, canonical_guid: "row-parent-message", receipt: "e".repeat(64) },
        { direction: "in", logical_id: child, canonical_guid: "row-child-reply", receipt: "f".repeat(64) },
      ],
    } }));
}
function input(raw = page()) {
  return { scope, threadedReplies: true, newestRequest: receipt.request, receipt, rawPage: raw,
    rows: parseThreadPage(raw).items, bindings, withdrawnGUIDs: [] as string[] };
}
function expectNoNesting(candidate: ReturnType<typeof input>) {
  const result = projectSyncedReplies(candidate);
  assert.equal(result.childrenByParent.size, 0);
  assert.deepEqual(result.topLevel.map(r => r.guid), candidate.rows.map(r => r.guid));
}
function expectFlat(candidate: ReturnType<typeof input>) {
  expectNoNesting(candidate);
  assert.equal(projectSyncedReplies(candidate).replyTargets.size, 0);
}
test("fresh decoded page offers the exact rendered Reply target and projects one nested child", () => {
  const draft = input();
  const result = projectSyncedReplies(draft);
  assert.deepEqual(result.replyTargets.get("row-parent"), { lane: "instinct", kind: "reply_id", id: parent + ":reply" });
  assert.deepEqual(result.topLevel.map(r => r.guid), ["row-parent", "row-other"]);
  assert.deepEqual(result.childrenByParent.get("row-parent")?.map(r => r.guid), ["row-child"]);
  // This pure projection never modifies saved rows, source ordering or native quotes.
  assert.deepEqual(draft.rows.map(r => r.guid), ["row-parent", "row-other", "row-child"]);
  assert.equal(draft.rows[2].reply_to?.guid, "native-unrelated");
});
test("direct display rows reject malformed states while preserving unrelated valid targets", () => {
  const candidate = input();
  for (const state of [["uncertain"], "unsupported"] as const) {
    const rows = candidate.rows.map(row => row.guid === "row-child"
      ? { ...row, turn: { ...row.turn!, state } } as typeof row : row);
    const result = projectSyncedReplies({ ...candidate, rows });
    assert.equal(result.childrenByParent.size, 0);
    assert.equal(result.replyTargets.has("row-child"), false);
    assert.equal(result.replyTargets.has("row-parent"), true);
  }
});
test("placeholder or unverified stable identity cannot supply a target", () => {
  const draft = input();
  draft.bindings = bindings.filter(b => b.guid !== "row-parent");
  expectNoNesting(draft);
  assert.equal(projectSyncedReplies(draft).replyTargets.has("row-parent"), false);
  const placeholder = input(page([{ ...parentRow, origin: "placeholder" }, otherRow, childRow].map(r =>
    r.origin === "placeholder" ? { ...r, guid: "placeholder:parent", origin: "mairon" } : r)));
  expectNoNesting(placeholder);
});
test("a missing or duplicate rendered parent or child stays flat", () => {
  expectNoNesting(input(page([otherRow, childRow])));
  expectNoNesting(input(page([parentRow, otherRow])));
  const draft = input();
  draft.rows = [...draft.rows, draft.rows[0]];
  expectNoNesting(draft);
  expectNoNesting({ ...input(), bindings: [...bindings, ...bindings.slice(0, 1)] });
  expectNoNesting({ ...input(), bindings: [...bindings, ...bindings.slice(1, 2)] });
});
test("fresh request, scope, pairing generation, revision and epoch are all required", () => {
  for (const key of ["account", "conversation", "epoch", "revision", "pairingGeneration"] as const) {
    const draft = input();
    const changed = { ...scope, [key]: "changed" };
    expectFlat({ ...draft, scope: changed } as typeof draft);
    expectNoNesting({ ...draft, bindings: draft.bindings.map((b, i) => i ? b : { ...b, scope: changed }) } as typeof draft);
  }
  const draft = input();
  expectFlat({ ...draft, newestRequest: "newest-3" } as typeof draft);
  expectFlat(input({ ...page(), epoch: "obsolete" }));
  expectFlat(input({ ...page(), app_reply_links: { revision: "obsolete", edges: [edge] } }));
});
test("stale, reset, older pages and withdrawal leave no cached grouping", () => {
  for (const delta of [{ stale: true }, { reset: true }, { stale: "false" }, { stale: undefined }]) {
    const draft = input({ ...page(), ...delta });
    expectFlat(draft);
    assert.equal(projectSyncedReplies(draft).replyTargets.size, 0);
  }
  const draft = input();
  expectFlat({ ...draft, receipt: { ...receipt, mode: "before" } } as typeof draft);
  expectNoNesting({ ...draft, withdrawnGUIDs: ["row-parent"] });
  expectNoNesting(input(page([parentRow, otherRow, { ...childRow, retracted: true }])));
});
test("unknown, duplicate, self and cyclic edges remain flat", () => {
  for (const edges of [[{ ...edge, parent_id: other, parent_kind: "native_quote" }],
    [{ ...edge, parent_id: "00000000-0000-4000-8000-000000000008" }], [edge, edge],
    [{ ...edge, parent_id: child, parent_kind: "message_id" }],
    [{ ...edge, parent_id: other, parent_kind: "message_id" },
      { child_id: other, parent_id: child, parent_kind: "message_id" }]]) {
    expectNoNesting(input(page(undefined, edges)));
  }
});
test("message and answer identities do not form a cycle merely by sharing a turn id", () => {
  const independent = input(page([parentRow, childRow, parentMessageRow, childReplyRow], [
    { child_id: parent, parent_id: child, parent_kind: "reply_id" },
    { child_id: child, parent_id: parent, parent_kind: "reply_id" },
  ]));
  const result = projectSyncedReplies(independent);
  assert.deepEqual(result.childrenByParent.get("row-child-reply")?.map(row => row.guid), ["row-parent-message"]);
  assert.deepEqual(result.childrenByParent.get("row-parent")?.map(row => row.guid), ["row-child"]);
});
test("after restart or reconnect only independently reacquired fresh evidence can nest", () => {
  const prior = input();
  assert.equal(projectSyncedReplies(prior).childrenByParent.size, 1);
  expectFlat({ ...prior, bindings: [] });
  expectFlat({ ...prior, newestRequest: "newest-3" } as typeof prior);
  const fresh = { ...input(), newestRequest: "newest-3", receipt: { ...receipt, request: "newest-3" },
    bindings: bindings.map(b => ({ ...b, request: "newest-3" })) };
  const result = projectSyncedReplies(fresh);
  assert.equal(result.childrenByParent.get("row-parent")?.filter(r => r.guid === "row-child").length, 1);
});

test("Reply capability must be current and explicit", () => {
  const draft = { ...input(), threadedReplies: false };
  expectFlat(draft);
  assert.equal(projectSyncedReplies(draft).replyTargets.size, 0);
});
test("one fixture send stays flat, and only the authenticated readback nests its child", () => {
  const initial = input(page([parentRow, otherRow], []));
  const selected = projectSyncedReplies(initial).replyTargets.get("row-parent");
  assert.deepEqual(selected, { lane: "instinct", kind: "reply_id", id: parent + ":reply" });
  // Synthetic caller boundary only: there is no transport or real send in this draft.
  const fixtureSends = [{ text: "fixture reply", reply_to: selected }];
  assert.deepEqual(fixtureSends, [{ text: "fixture reply", reply_to: {
    lane: "instinct", kind: "reply_id", id: parent + ":reply",
  } }]);
  expectNoNesting(input(page(undefined, []))); // a physical quote alone is not an app receipt
  const result = projectSyncedReplies(input());
  assert.deepEqual(result.childrenByParent.get("row-parent")?.map(r => r.guid), ["row-child"]);
  assert.equal(result.topLevel.some(r => r.guid === "row-child"), false);
  assert.equal(fixtureSends.length, 1);
});

test("stock or unnegotiated pages cannot use a logical edge as row provenance", () => {
  for (const raw of [ { ...page(), transcript_proof: undefined },
    { ...page(), transcript_proof: { ...page().transcript_proof, contract: "other-contract" } } ]) {
    const draft = input(raw);
    expectFlat(draft);
    assert.equal(projectSyncedReplies(draft).replyTargets.size, 0);
  }
  const draft = input();
  const unnegotiated = { ...draft, receipt: { ...receipt, transcriptContract: "" } };
  expectFlat(unnegotiated);
  assert.equal(projectSyncedReplies(unnegotiated).replyTargets.size, 0);
});
test("each side requires one matching direction, GUID, logical ID and sealed receipt", () => {
  for (const index of [0, 1]) for (const mutation of [
    { direction: index === 0 ? "out" : "in" }, { canonical_guid: "wrong-row" },
    { logical_id: other }, { receipt: "not-a-seal" },
  ]) {
    const raw = page();
    Object.assign(raw.transcript_proof.same_row_receipts[index], mutation);
    const draft = input(raw);
    expectNoNesting(draft);
    assert.equal(projectSyncedReplies(draft).replyTargets.has(index === 0 ? "row-parent" : "row-child"), false);
  }
  for (const index of [0, 1]) {
    const raw = page();
    raw.transcript_proof.same_row_receipts.splice(index, 1);
    expectNoNesting(input(raw));
  }
  const raw = page();
  raw.transcript_proof.same_row_receipts.push({ ...raw.transcript_proof.same_row_receipts[0],
    canonical_guid: "forged-alias", receipt: "e".repeat(64) });
  const ambiguous = input(raw);
  expectNoNesting(ambiguous);
  assert.equal(projectSyncedReplies(ambiguous).replyTargets.has("row-parent"), false);
});
test("the authenticated provenance scope cannot be replaced by fields from a page", () => {
  for (const changed of [{ binding: "e".repeat(64) }, { epoch: "old" }, { destination: "different-lane" }]) {
    const raw = page();
    Object.assign(raw.transcript_proof.scope, changed);
    const draft = input(raw);
    expectFlat(draft);
    assert.equal(projectSyncedReplies(draft).replyTargets.size, 0);
  }
});
test("canonical pending turn:<child UUID> stays flat and cannot offer Reply, even with a purported binding", () => {
  const placeholder = "turn:" + child;
  const raw = page([parentRow, otherRow, {
    ...childRow, guid: placeholder, turn: { ...childRow.turn, state: "pending" },
  }]);
  raw.transcript_proof.same_row_receipts[1].canonical_guid = placeholder;
  const draft = input(raw);
  draft.bindings = bindings.map(b => b.guid === "row-child" ? { ...b, guid: placeholder } : b);
  const actual = projectSyncedReplies(draft);
  assert.deepEqual({
    offered: actual.replyTargets.has(placeholder),
    nested: actual.childrenByParent.get("row-parent")?.length ?? 0,
  }, { offered: false, nested: 0 });
  assert.equal(actual.topLevel.filter(r => r.guid === placeholder).length, 1);
});

test("invalid final edge snapshot cannot return Reply targets from otherwise valid receipts", () => {
  const valid = page();
  for (const raw of [{ ...valid, app_reply_links: undefined },
    { ...valid, app_reply_links: { revision: "stale", edges: [edge] } },
    { ...valid, app_reply_links: { revision: scope.revision, edges: {} } },
    { ...valid, app_reply_links: { revision: scope.revision, edges: Array(51).fill(edge) } }]) {
    const result = projectSyncedReplies(input(raw));
    assert.equal(result.childrenByParent.size, 0);
    assert.equal(result.replyTargets.size, 0);
  }
});

test("local bindings mirror the producer reservation and count other opaque identifiers", () => {
  const exercise = (alias: string) => {
    const raw = page();
    raw.transcript_proof.same_row_receipts.push({ ...raw.transcript_proof.same_row_receipts[1],
      canonical_guid: alias, receipt: "e".repeat(64) });
    const candidate = input(raw);
    candidate.bindings = [...bindings, proof(alias, child, "message_id")];
    return projectSyncedReplies(candidate);
  };
  const synthetic = exercise(`turn:${child}`);
  assert.deepEqual(synthetic.childrenByParent.get("row-parent")?.map(row => row.guid), ["row-child"]);
  assert.equal(synthetic.replyTargets.has(`turn:${child}`), false);
  const ambiguous = exercise("placeholder:child");
  assert.equal(ambiguous.childrenByParent.size, 0);
  assert.equal(ambiguous.replyTargets.has("row-child"), false);
  assert.equal(ambiguous.replyTargets.has("placeholder:child"), false);
});

test("proof uses canonical lowercase ledger UUIDs without case folding", () => {
  const raw = page();
  raw.transcript_proof.same_row_receipts[1].logical_id = "00000000-0000-4000-8000-0000000000AB";
  expectFlat(input(raw));
});
