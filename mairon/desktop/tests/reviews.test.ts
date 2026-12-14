import { test } from "node:test";
import assert from "node:assert/strict";
import { cardKey, decisionPayload } from "../src/model.ts";
test("approval retains the full displayed revision", () => {
  const card = {
    repository: "example/project",
    title: "Review",
    head: "a".repeat(40),
    number: 10,
    decisions: true,
    url: "",
    workflow: "review",
    evidence: [],
  };
  assert.equal(decisionPayload(card, "approve").workflow, card.workflow);
  assert.equal(decisionPayload(card, "approve").head, card.head);
  assert.notEqual(cardKey(card), cardKey({ ...card, head: "b".repeat(40) }));
  assert.throws(() =>
    decisionPayload({ ...card, head: "a".repeat(7) }, "approve"),
  );
  assert.throws(() =>
    decisionPayload({ ...card, decisions: false }, "approve"),
  );
});
