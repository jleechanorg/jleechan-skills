import { test } from "node:test";
import assert from "node:assert/strict";
import { failedDeliveryState, withoutTurn } from "../src/chatState.ts";

test("a 409 on a submitted reply is not_sent only with a matching not_sent receipt", () => {
  assert.equal(failedDeliveryState(true, { status: 409 }), "uncertain");
  assert.equal(failedDeliveryState(true, { status: 409, notSent: true }), "not_sent");
  assert.equal(failedDeliveryState(true, { status: 502 }), "uncertain");
  assert.equal(failedDeliveryState(false, { status: 502 }), "not_sent");
  assert.equal(failedDeliveryState(true, { status: 422 }), "not_sent");
});

test("canceling a turn on a lane with no stored turns does not throw", () => {
  assert.deepEqual(withoutTurn({}, "dot", "a"), { dot: [] });
  const turn = { id: "a", lane: "dot" } as never;
  assert.deepEqual(withoutTurn({ dot: [turn] }, "dot", "a"), { dot: [] });
});
