import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { parseThreadPage } from "../src/chatState.ts";
import { projectReadback, readVerifiedReplyPage } from "../src/syncedReplyReadback.ts";

const parent = "00000000-0000-4000-8000-000000000011";
const child = "00000000-0000-4000-8000-000000000012";
const request = "newest-2";
const scope = { lane: "instinct", account: "fixture-account", conversation: "fixture-thread",
  epoch: "epoch-a", revision: "f".repeat(64), pairingGeneration: "pair-a", provenanceBinding: "a".repeat(64) } as const;
const receipt = { scope, request, mode: "newest", transcriptContract: "scope-receipts-v1" } as const;
const items = [
  { guid: "parent", ts: 1, from_me: false, text: "parent", origin: "external", turn: { id: null, answers: parent, state: "replied" } },
  { guid: "child", ts: 2, from_me: true, text: "child", origin: "mairon", turn: { id: child, answers: null, state: "replied" } },
];
const claims = [
  { direction: "in", logical_id: parent, canonical_guid: "parent", receipt: "b".repeat(64) },
  { direction: "out", logical_id: child, canonical_guid: "child", receipt: "c".repeat(64) },
];
function page() {
  return { items, next_after: "next", prev_before: null, stale: false, reset: false,
    has_more: false, has_earlier: false, epoch: scope.epoch,
    app_reply_links: { revision: scope.revision, edges: [{ child_id: child, parent_id: parent, parent_kind: "reply_id" }],
      issued: [{ logical_id: parent, kind: "reply_id", id: parent + ":reply" },
        { logical_id: child, kind: "message_id", id: child }] },
    transcript_proof: { scope: { binding: scope.provenanceBinding, epoch: scope.epoch, destination: "instinct" },
      contract: receipt.transcriptContract, same_row_receipts: claims } };
}
async function input(rawPage: unknown = page()) {
  const verifiedPage = await readVerifiedReplyPage(receipt, async (expected) => {
    assert.deepEqual(expected, receipt);
    return { body: JSON.stringify(rawPage), receipt };
  });
  const result: Parameters<typeof projectReadback>[0] = { currentScope: scope, newestRequest: request,
    threadedReplies: true, verifiedPage, rows: parseThreadPage(page()).items, withdrawnGUIDs: [] };
  return result;
}
function flat(candidate: Parameters<typeof projectReadback>[0]) {
  const result = projectReadback(candidate);
  assert.equal(result.childrenByParent.size, 0);
  assert.equal(result.replyTargets.size, 0);
  assert.deepEqual(result.topLevel.map(r => r.guid), ["parent", "child"]);
}
test("verified current readback selects the intended parent and never rewrites visible IDs", async () => {
  const candidate = await input();
  const result = projectReadback(candidate);
  assert.deepEqual(result.childrenByParent.get("parent")?.map(x => x.guid), ["child"]);
  assert.deepEqual(result.replyTargets.get("parent"), {lane: "instinct", kind: "reply_id", id: parent + ":reply"});
  assert.deepEqual(candidate.rows.map(r => r.guid), ["parent", "child"]);
});
test("producer origins are required for the matching authenticated binding direction", async () => {
  const candidate = await input();
  for (const [guid, origin] of [["parent", "mairon"], ["child", "external"]] as const) {
    const rows = candidate.rows.map(row => row.guid === guid ? { ...row, origin } : row);
    const result = projectReadback({ ...candidate, rows });
    assert.equal(result.childrenByParent.size, 0);
    assert.deepEqual(result.topLevel.map(row => row.guid), ["parent", "child"]);
  }
  const badTurn = candidate.rows.map(row => row.guid === "parent"
    ? { ...row, turn: { ...row.turn!, answers: "other-turn" } } : row);
  assert.equal(projectReadback({ ...candidate, rows: badTurn }).childrenByParent.size, 0);
  for (const state of [["uncertain"], "unsupported"] as const) {
    const malformed = candidate.rows.map(row => row.guid === "child"
      ? { ...row, turn: { ...row.turn!, state } } : row);
    const result = projectReadback({ ...candidate, rows: malformed });
    assert.equal(result.childrenByParent.size, 0);
    assert.equal(result.replyTargets.has("child"), false);
    assert.equal(result.replyTargets.has("parent"), true);
  }
  const malformedSnapshot = structuredClone(page());
  malformedSnapshot.items[1] = { ...malformedSnapshot.items[1], turn: { id: child, answers: null, state: ["uncertain"] } } as typeof malformedSnapshot.items[number];
  assert.equal(projectReadback(await input(malformedSnapshot)).childrenByParent.size, 0);
});
test("unverified page and plain or copied token cannot confer proof", async () => {
  const candidate = await input();
  flat({ ...candidate, verifiedPage: null });
  flat({ ...candidate, verifiedPage: { ...candidate.verifiedPage } as NonNullable<typeof candidate.verifiedPage> });
  flat({ ...candidate, verifiedPage: { body: page(), receipt } as unknown as NonNullable<typeof candidate.verifiedPage> });
});
test("old request, wrong conversation or pairing and non-newest request stay flat", async () => {
  const candidate = await input();
  flat({ ...candidate, newestRequest: "newest-3" });
  for (const key of ["conversation", "pairingGeneration", "account", "revision", "provenanceBinding"]) {
    flat({ ...candidate, currentScope: { ...scope, [key]: "different" } });
  }
  assert.equal(await readVerifiedReplyPage({ ...receipt, mode: "before" }, async () => {
    assert.fail("cannot negotiate older or streaming read");
  }), null);
});
test("no nesting without both directionally correct receipts or a current revision edge", async () => {
  const p = page();
  for (const same_row_receipts of [claims.slice(1), [{ ...claims[0], direction: "out" }, claims[1]], [claims[0], claims[0], claims[1]]]) {
    const result = projectReadback(await input({ ...p, transcript_proof: { ...p.transcript_proof, same_row_receipts } }));
    assert.equal(result.childrenByParent.size, 0);
    assert.equal(result.replyTargets.has("parent"), false);
  }
  flat(await input({ ...p, app_reply_links: { ...p.app_reply_links, revision: "prior" } }));
});
test("stale, reset or withdrawn evidence is not carried to the next render", async () => {
  const p = page();
  flat(await input({ ...p, stale: true }));
  flat(await input({ ...p, reset: true }));
  const result = projectReadback({ ...await input(), withdrawnGUIDs: ["parent"] });
  assert.equal(result.childrenByParent.size, 0);
  assert.equal(result.replyTargets.has("parent"), false);
});
test("the renderer cannot substitute another body for bytes bound to the verified fetch", async () => {
  const candidate = await input({ ...page(), app_reply_links: null });
  const extra = { ...candidate, rawPage: page(), transportReceipt: receipt };
  flat(extra);
});
test("verifier rejects separately mismatched scope, request, body and negotiation", async () => {
  for (const invalid of [{ ...receipt, request: "other" }, { ...receipt, scope: { ...scope, epoch: "old" } },
    { ...receipt, transcriptContract: "different" }]) {
    assert.equal(await readVerifiedReplyPage(receipt, async () => ({ body: JSON.stringify(page()), receipt: invalid })), null);
  }
  assert.equal(await readVerifiedReplyPage(receipt, async () => ({ body: "not json", receipt })), null);
  assert.equal(await readVerifiedReplyPage(receipt, async () => { throw new Error("timeout"); }), null);
});
test("a returned envelope cannot be mutated after verification to replace the parsed body", async () => {
  const reply = { body: JSON.stringify({ ...page(), app_reply_links: null }), receipt };
  const verifiedPage = await readVerifiedReplyPage(receipt, async () => reply);
  reply.body = JSON.stringify(page());
  flat({ ...await input(), verifiedPage });
});

test("only the producer-reserved turn alias is ignored before ambiguity checks", async () => {
  const exercise = async (alias: string) => {
    const raw = page();
    raw.transcript_proof.same_row_receipts = [...claims,
      { ...claims[1], canonical_guid: alias, receipt: "d".repeat(64) }];
    return projectReadback(await input(raw));
  };
  const synthetic = await exercise(`turn:${child}`);
  assert.deepEqual(synthetic.childrenByParent.get("parent")?.map(row => row.guid), ["child"]);
  assert.equal(synthetic.replyTargets.has("child"), true);
  assert.equal(synthetic.replyTargets.has(`turn:${child}`), false);

  const ambiguous = await exercise("placeholder:child");
  assert.equal(ambiguous.childrenByParent.size, 0);
  assert.equal(ambiguous.replyTargets.has("child"), false);
  assert.equal(ambiguous.replyTargets.has("placeholder:child"), false);
});

test("a uniquely verified opaque provider GUID is eligible regardless of an unreserved prefix", async () => {
  const raw = page();
  const opaqueGuid = "placeholder:child";
  raw.items = [items[0], { ...items[1], guid: opaqueGuid }];
  raw.transcript_proof.same_row_receipts = [claims[0], { ...claims[1], canonical_guid: opaqueGuid }];
  const candidate = { ...await input(raw), rows: parseThreadPage(raw).items };
  const result = projectReadback(candidate);
  assert.deepEqual(result.childrenByParent.get("parent")?.map(row => row.guid), [opaqueGuid]);
  assert.deepEqual(result.replyTargets.get(opaqueGuid), { lane: "instinct", kind: "message_id", id: child });
});

test("a malformed revision is rejected before a transport fetch", async () => {
  let calls = 0;
  const malformed = { ...receipt, scope: { ...scope, revision: "x".repeat(129) } };
  assert.equal(await readVerifiedReplyPage(malformed, async () => { calls++; return null; }), null);
  assert.equal(calls, 0);
});


test("real isolated producer readback offers only current accepted target IDs", async () => {
  const fixturePath = fileURLToPath(new URL("./fixtures/first_reply_readback.py", import.meta.url));
  const fixture = JSON.parse(execFileSync("python3", [fixturePath], { encoding: "utf8", timeout: 10000 }));
  const raw = JSON.parse(fixture.body);
  assert.deepEqual(raw.app_reply_links, { revision: fixture.revision, edges: [], issued: [
    { logical_id: fixture.parent, kind: "reply_id", id: fixture.parent + ":reply" },
    { logical_id: fixture.parent, kind: "message_id", id: fixture.parent },
  ] });
  const currentScope = { ...scope, epoch: fixture.epoch, revision: fixture.revision, provenanceBinding: fixture.binding };
  const expected = { ...receipt, scope: currentScope };
  const display = {
    currentScope, newestRequest: request, threadedReplies: fixture.threadedReplies,
    rows: parseThreadPage(raw).items, withdrawnGUIDs: [],
  };
  async function render(body: string) {
    const verifiedPage = await readVerifiedReplyPage(expected, async () => ({ body, receipt: expected }));
    return projectReadback({ ...display, verifiedPage });
  }
  const first = await render(fixture.body);
  assert.deepEqual([...first.replyTargets], [
    [fixture.replyGuid, { lane: "instinct", kind: "reply_id", id: fixture.parent + ":reply" }],
    [fixture.guid, { lane: "instinct", kind: "message_id", id: fixture.parent }],
  ]);
  assert.deepEqual(first.topLevel, display.rows);
  assert.equal(first.childrenByParent.size, 0);
  for (const body of [fixture.missing, fixture.legacy, fixture.wrongRevision, fixture.uncertain,
    JSON.stringify({ ...raw, app_reply_links: { ...raw.app_reply_links, issued: Array(201).fill(raw.app_reply_links.issued[0]) } }),
    JSON.stringify({ ...raw, app_reply_links: undefined }),
    JSON.stringify({ ...raw, stale: true }),
    JSON.stringify({ ...raw, app_reply_links: { revision: "0".repeat(64), edges: [] } })]) {
    const result = await render(body);
    assert.equal(result.replyTargets.size, 0);
    assert.equal(result.childrenByParent.size, 0);
    assert.deepEqual(result.topLevel, display.rows);
  }
});
