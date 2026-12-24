// Destination (lane) checks for the desktop chat.
//
// Each check gets an increasing id. A reply is applied only when it is newer than the
// newest reply already applied, so a late answer from an older check can never undo a
// fresher one, yet a slow check that answers while a newer one is still in flight is
// not thrown away. The last good list is kept through an outage so drafts and lane
// shortcuts stay; the empty state appears only when a successful check reports zero
// lanes, never because a check failed.

export const LANE_OUTAGE =
  "Destinations are unavailable. Drafts stay on this computer.";

export type LaneCheck<L> = {
  lanes: L[];
  started: number;
  applied: number;
  cancelled: number;
  pending: number;
  outcome: "none" | "ok" | "failed";
};

export type LaneView<L> = {
  lanes: L[];
  loading: boolean;
  error: string;
  empty: boolean;
  reachable: boolean;
  stale: boolean;
};

export function initialLaneCheck<L>(): LaneCheck<L> {
  return { lanes: [], started: 0, applied: 0, cancelled: 0, pending: 0, outcome: "none" };
}

export function startCheck<L>(state: LaneCheck<L>): { state: LaneCheck<L>; id: number } {
  const id = state.started + 1;
  return { state: { ...state, started: id, pending: state.pending + 1 }, id };
}

function settle<L>(
  state: LaneCheck<L>,
  id: number,
  apply: (state: LaneCheck<L>) => LaneCheck<L>,
): LaneCheck<L> {
  if (id <= state.cancelled || id > state.started) return state;
  const released = { ...state, pending: Math.max(0, state.pending - 1) };
  if (id <= state.applied) return released;
  return apply({ ...released, applied: id });
}

export function checkSucceeded<L>(
  state: LaneCheck<L>,
  id: number,
  lanes: unknown,
): LaneCheck<L> {
  if (!Array.isArray(lanes)) return checkFailed(state, id);
  return settle(state, id, (next) => ({ ...next, lanes: lanes as L[], outcome: "ok" }));
}

export function checkFailed<L>(state: LaneCheck<L>, id: number): LaneCheck<L> {
  return settle(state, id, (next) => ({ ...next, outcome: "failed" }));
}

// Drop every check in flight, e.g. when the chat unmounts.
export function cancelChecks<L>(state: LaneCheck<L>): LaneCheck<L> {
  return { ...state, cancelled: state.started, pending: 0 };
}

// The timer skips a tick while a check is still out, so slow replies do not pile up.
// A manual Retry or Refresh starts a check regardless.
export function shouldPoll<L>(state: LaneCheck<L>): boolean {
  return state.pending === 0;
}

export function laneView<L>(state: LaneCheck<L>): LaneView<L> {
  const failed = state.outcome === "failed";
  return {
    lanes: state.lanes,
    loading: state.outcome === "none" && state.lanes.length === 0,
    error: failed ? LANE_OUTAGE : "",
    empty: state.outcome === "ok" && state.lanes.length === 0,
    reachable: state.outcome === "ok",
    stale: failed && state.lanes.length > 0,
  };
}
