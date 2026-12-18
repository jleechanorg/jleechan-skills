import assert from "node:assert/strict";
import test from "node:test";
import { isChatNearTail } from "../src/chatScroll.ts";

test("follows a reader at the end, not a reader up-thread or an unlaid-out pane", () => {
  const view = { scrollHeight: 2200, clientHeight: 500 };
  assert.equal(isChatNearTail({ ...view, scrollTop: 1699.5 }), true);
  assert.equal(isChatNearTail({ ...view, scrollTop: 130 }), false);
  assert.equal(isChatNearTail({ scrollHeight: 0, clientHeight: 0, scrollTop: 0 }), false);
});
