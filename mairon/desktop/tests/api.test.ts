import { test } from "node:test";
import assert from "node:assert/strict";
import { chat, work } from "../src/api.ts";

const ID = "12345678-1234-4234-8234-123456789abc";

function reply(status: number, body: object) {
  globalThis.fetch = async () =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function failure(call: Promise<unknown>) {
  try {
    await call;
  } catch (error) {
    return error as Error & { status: number; notSent: boolean };
  }
  assert.fail("expected the request to fail");
}

test("a destination change refused before dispatch is not sent and says why", async () => {
  reply(409, { error: "Destination changed. Select it again.", not_sent: true, id: ID, lane: "dot" });
  const error = await failure(chat({ op: "send", id: ID, lane: "dot", text: "hi" }));
  assert.equal(error.status, 409);
  assert.equal(error.notSent, true);
  assert.equal(error.message, "Destination changed. Select it again.");
});

test("a 409 without a matching not_sent receipt stays unconfirmed", async () => {
  reply(409, { error: "This message ID already belongs to another payload" });
  const error = await failure(chat({ op: "send", id: ID, lane: "dot", text: "hi" }));
  assert.equal(error.notSent, false);
  reply(409, { error: "Destination changed. Select it again.", not_sent: true, id: ID, lane: "other" });
  assert.equal((await failure(chat({ op: "send", id: ID, lane: "dot", text: "hi" }))).notSent, false);
});

test("a work-API 409 keeps the review revision wording", async () => {
  reply(409, { error: "stale" });
  const error = await failure(work({ op: "decide" }));
  assert.equal(error.message, "The revision changed. Refresh to review the latest commit.");
});
