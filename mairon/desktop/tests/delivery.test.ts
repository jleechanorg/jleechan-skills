import { test } from "node:test";
import assert from "node:assert/strict";
import { failedDeliveryState, mergeTurn, withoutTurn } from "../src/chatState.ts";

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

test("mergeTurn preserves existing error when rejecting a state downgrade", () => {
  const uncertain = {
    id: "t1",
    lane: "instinct",
    text: "with file",
    state: "uncertain" as const,
    createdAt: 1000,
    attachmentNames: ["shot.png"],
  };
  const downgraded = mergeTurn(uncertain, {
    id: "other",
    lane: "other-lane",
    state: "not_sent",
    error: "Delayed 422 from stale attempt",
  });
  assert.equal(downgraded.id, "t1");
  assert.equal(downgraded.lane, "instinct");
  assert.equal(downgraded.state, "uncertain");
  assert.equal(downgraded.error, undefined);
  assert.deepEqual(downgraded.attachmentNames, ["shot.png"]);

  const withPriorError = { ...uncertain, error: "Waiting for receipt" };
  const keptError = mergeTurn(withPriorError, {
    state: "not_sent",
    error: "Delayed 422 from stale attempt",
  });
  assert.equal(keptError.state, "uncertain");
  assert.equal(keptError.error, "Waiting for receipt");

  // Same-rank and higher-rank transitions still accept error updates.
  assert.equal(
    mergeTurn(uncertain, { state: "uncertain", error: "Still pending" }).error,
    "Still pending",
  );
  const sending = { ...uncertain, state: "sending" as const };
  const failed = mergeTurn(sending, { state: "not_sent", error: "422 rejected" });
  assert.equal(failed.state, "not_sent");
  assert.equal(failed.error, "422 rejected");
  assert.equal(
    mergeTurn(uncertain, { error: "Network note" }).error,
    "Network note",
  );
});
