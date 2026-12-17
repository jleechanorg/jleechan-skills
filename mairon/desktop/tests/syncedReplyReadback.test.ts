import assert from "node:assert/strict";
import { test } from "node:test";
import { parseThreadPage } from "../src/chatState.ts";
import { projectReadback } from "../src/syncedReplyReadback.ts";

const parent = "00000000-0000-4000-8000-000000000011";
const child = "00000000-0000-4000-8000-000000000012";
const request = "newest-2";
const scope = { lane: "instinct", account: "fixture-account", conversation: "fixture-thread",
  epoch: "epoch-a", revision: "revision-a", pairingGeneration: "pair-a", provenanceBinding: "a".repeat(64) } as const;
const receipt = { scope, request, mode: "newest", transcriptContract: "scope-receipts-v1" } as const;
const items = [
  { guid: "parent", ts: 1, from_me: false, text: "parent", origin: "mairon", turn: { id: null, answers: parent, state: "replied" } },
  { guid: "child", ts: 2, from_me: true, text: "child", origin: "mairon", turn: { id: child, answers: null, state: "replied" } },
];
const claims = [
  { direction: "in", logical_id: parent, canonical_guid: "parent", receipt: "b".repeat(64) },
  { direction: "out", logical_id: child, canonical_guid: "child", receipt: "c".repeat(64) },
];
function page() {
  return { items, next_after: "next", prev_before: null, stale: false, reset: false,
    has_more: false, has_earlier: false, epoch: scope.epoch,
    app_reply_links: { revision: scope.revision, edges: [{ child_id: child, parent_id: parent, parent_kind: "reply_id" }] },
    transcript_proof: { scope: { binding: scope.provenanceBinding, epoch: scope.epoch, destination: "instinct" },
      contract: receipt.transcriptContract, same_row_receipts: claims } };
}
function input() {
  const rawPage = page();
  const result: Parameters<typeof projectReadback>[0] = { currentScope: scope, newestRequest: request,
    threadedReplies: true, rawPage, rows: parseThreadPage(rawPage).items, withdrawnGUIDs: [], transportReceipt: receipt };
  return result;
}
function flat(candidate: Parameters<typeof projectReadback>[0]) {
  const result = projectReadback(candidate);
  assert.equal(result.childrenByParent.size, 0);
  assert.equal(result.replyTargets.size, 0);
  assert.deepEqual(result.topLevel.map(r => r.guid), ["parent", "child"]);
}
test("verified current readback selects the intended parent and never rewrites visible IDs", () => {
  const candidate = input();
  const result = projectReadback(candidate);
  assert.deepEqual(result.childrenByParent.get("parent")?.map(x => x.guid), ["child"]);
  assert.deepEqual(result.replyTargets.get("parent"), {lane: "instinct", kind: "reply_id", id: parent + ":reply"});
  assert.deepEqual(candidate.rows.map(r => r.guid), ["parent", "child"]);
});
test("page fields alone cannot negotiate, even with a seemingly complete receipt array", () => {
  flat({ ...input(), transportReceipt: null, rawPage: { ...page(), transportReceipt: receipt } });
});
test("old request, wrong conversation or pairing and non-newest request stay flat", () => {
  flat({ ...input(), newestRequest: "newest-3" });
  for (const key of ["conversation", "pairingGeneration", "account", "revision", "provenanceBinding"]) {
    flat({ ...input(), currentScope: { ...scope, [key]: "different" } });
  }
  flat({ ...input(), transportReceipt: { ...receipt, mode: "before" } });
});
test("no nesting without both directionally correct receipts or a current revision edge", () => {
  const p = page();
  for (const same_row_receipts of [claims.slice(1), [{ ...claims[0], direction: "out" }, claims[1]], [claims[0], claims[0], claims[1]]]) {
    const result = projectReadback({ ...input(), rawPage: { ...p, transcript_proof: { ...p.transcript_proof, same_row_receipts } } });
    assert.equal(result.childrenByParent.size, 0);
    assert.equal(result.replyTargets.has("parent"), false);
  }
  flat({ ...input(), rawPage: { ...p, app_reply_links: { ...p.app_reply_links, revision: "prior" } } });
});
test("stale, reset or withdrawn evidence is not carried to the next render", () => {
  const p = page();
  flat({ ...input(), rawPage: { ...p, stale: true } });
  flat({ ...input(), rawPage: { ...p, reset: true } });
  const result = projectReadback({ ...input(), withdrawnGUIDs: ["parent"] });
  assert.equal(result.childrenByParent.size, 0);
  assert.equal(result.replyTargets.has("parent"), false);
});
