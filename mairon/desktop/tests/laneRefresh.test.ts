import { test } from "node:test";
import assert from "node:assert/strict";
import {
  LANE_OUTAGE,
  cancelChecks,
  checkFailed,
  checkSucceeded,
  initialLaneCheck,
  laneView,
  shouldPoll,
  startCheck,
} from "../src/laneRefresh.ts";
import type { LaneCheck } from "../src/laneRefresh.ts";

type Lane = { id: string; online: boolean };
const mac: Lane = { id: "mac", online: true };
const instinct: Lane = { id: "instinct", online: true };

function start(state: LaneCheck<Lane>) {
  return startCheck(state);
}

test("before any reply the list is loading, with no banner and no empty state", () => {
  const view = laneView(initialLaneCheck<Lane>());
  assert.equal(view.loading, true);
  assert.equal(view.error, "");
  assert.equal(view.empty, false);
  assert.deepEqual(view.lanes, []);
});

test("a first-load failure shows an outage, not 'no destinations'", () => {
  const { state, id } = start(initialLaneCheck<Lane>());
  const view = laneView(checkFailed(state, id));
  assert.equal(view.error, LANE_OUTAGE);
  assert.equal(view.empty, false, "an outage must not read as an empty account");
  assert.equal(view.loading, false);
  assert.equal(view.reachable, false);
  assert.deepEqual(view.lanes, []);
});

test("the true empty state shows only after a successful check with zero lanes", () => {
  const { state, id } = start(initialLaneCheck<Lane>());
  const view = laneView(checkSucceeded(state, id, []));
  assert.equal(view.empty, true);
  assert.equal(view.error, "");
  assert.equal(view.reachable, true);
});

test("a malformed reply counts as a failure and keeps the last good lanes", () => {
  const first = start(initialLaneCheck<Lane>());
  let state = checkSucceeded(first.state, first.id, [mac]);
  const second = start(state);
  state = checkSucceeded(second.state, second.id, { lanes: "nope" });
  const view = laneView(state);
  assert.equal(view.error, LANE_OUTAGE);
  assert.deepEqual(view.lanes, [mac]);
  assert.equal(view.empty, false);
});

test("a failure after a good check keeps the lanes and marks them stale", () => {
  const first = start(initialLaneCheck<Lane>());
  let state = checkSucceeded(first.state, first.id, [instinct, mac]);
  const second = start(state);
  state = checkFailed(second.state, second.id);
  const view = laneView(state);
  assert.deepEqual(view.lanes, [instinct, mac], "shortcuts stay during an outage");
  assert.equal(view.error, LANE_OUTAGE);
  assert.equal(view.stale, true);
  assert.equal(view.reachable, false);
  assert.equal(view.empty, false);
});

test("a fresh successful check clears the banner and the stale mark", () => {
  const first = start(initialLaneCheck<Lane>());
  let state = checkFailed(first.state, first.id);
  assert.equal(laneView(state).error, LANE_OUTAGE);
  const second = start(state);
  state = checkSucceeded(second.state, second.id, [mac]);
  const view = laneView(state);
  assert.equal(view.error, "");
  assert.equal(view.stale, false);
  assert.equal(view.reachable, true);
  assert.deepEqual(view.lanes, [mac]);
});

test("a late failure from an older check never brings the banner back", () => {
  const older = start(initialLaneCheck<Lane>());
  const newer = start(older.state);
  let state = checkSucceeded(newer.state, newer.id, [mac]);
  state = checkFailed(state, older.id);
  const view = laneView(state);
  assert.equal(view.error, "");
  assert.equal(view.reachable, true);
  assert.deepEqual(view.lanes, [mac]);
});

test("a late success from an older check never overwrites a newer one", () => {
  const older = start(initialLaneCheck<Lane>());
  const newer = start(older.state);
  let state = checkSucceeded(newer.state, newer.id, [instinct, mac]);
  state = checkSucceeded(state, older.id, []);
  const view = laneView(state);
  assert.deepEqual(view.lanes, [instinct, mac]);
  assert.equal(view.empty, false);
});

test("an older success that lands while a newer check is in flight clears the banner", () => {
  // A slow relay: every reply takes longer than the poll interval, so a newer check has
  // always started before the older one answers. Recovery must still clear the outage.
  const first = start(initialLaneCheck<Lane>());
  let state = checkFailed(first.state, first.id);
  const slow = start(state);
  const newer = start(slow.state);
  state = checkSucceeded(newer.state, slow.id, [mac]);
  let view = laneView(state);
  assert.equal(view.error, "", "recovery reported by an in-flight check must clear the banner");
  assert.deepEqual(view.lanes, [mac]);
  // The newer check still decides the final state when it answers.
  state = checkFailed(state, newer.id);
  view = laneView(state);
  assert.equal(view.error, LANE_OUTAGE);
  assert.deepEqual(view.lanes, [mac]);
});

test("polling waits while a check is in flight; replies, stale or not, release it", () => {
  let state = initialLaneCheck<Lane>();
  assert.equal(shouldPoll(state), true);
  const older = start(state);
  assert.equal(shouldPoll(older.state), false);
  const newer = start(older.state);
  state = checkSucceeded(newer.state, newer.id, [mac]);
  assert.equal(shouldPoll(state), false, "the older check is still out");
  state = checkFailed(state, older.id);
  assert.equal(shouldPoll(state), true);
});

test("after cancel (unmount) no reply is applied", () => {
  const first = start(initialLaneCheck<Lane>());
  let state = checkSucceeded(first.state, first.id, [mac]);
  const pending = start(state);
  state = cancelChecks(pending.state);
  const failed = checkFailed(state, pending.id);
  assert.equal(laneView(failed).error, "");
  assert.deepEqual(laneView(failed).lanes, [mac]);
  const succeeded = checkSucceeded(state, pending.id, []);
  assert.deepEqual(laneView(succeeded).lanes, [mac]);
  assert.equal(shouldPoll(state), true);
});

test("outage then recovery then true empty: the full sequence", () => {
  let state = initialLaneCheck<Lane>();
  const steps: Array<[string, unknown]> = [
    ["ok", [instinct]],
    ["fail", null],
    ["fail", null],
    ["ok", [instinct, mac]],
    ["ok", []],
  ];
  const seen = steps.map(([kind, lanes]) => {
    const next = startCheck(state);
    state = kind === "ok"
      ? checkSucceeded(next.state, next.id, lanes)
      : checkFailed(next.state, next.id);
    const view = laneView(state);
    return [view.lanes.length, view.error !== "", view.empty, view.stale];
  });
  assert.deepEqual(seen, [
    [1, false, false, false],
    [1, true, false, true],
    [1, true, false, true],
    [2, false, false, false],
    [0, false, true, false],
  ]);
});
