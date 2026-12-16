import assert from "node:assert/strict";
import { test } from "node:test";
import { DesktopAttentionRuntime } from "../src/attentionRuntime.ts";
import { attentionReceiptSignature, isSufficientlyVisible, minimumReadIntersectionRatio, readIntersectionThresholds } from "../src/attentionVisibility.ts";

class MemoryStorage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}

const oldReply = {route: "instinct", guid: "old-guid", historical: true};
const reply = {route: "instinct", turn: "turn-1"};
const withGUID = {route: "instinct", turn: "turn-1", guid: "reply-guid-1"};
const emptyDecisionSnapshot = [];
const fixtureGeneration = "10000000-0000-4000-8000-000000000001";
const fixtureID = (n: number) => `20000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

test("desktop attention keeps in-app state across reload and coalesces the receipt/thread alias", () => {
  const storage = new MemoryStorage();
  const events: unknown[] = [];
  let nextID = 0;
  const options = {storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: (event: unknown) => events.push(event), createID: () => fixtureID(++nextID)};
  const runtime = new DesktopAttentionRuntime(options);
  runtime.apply({scope: "pair-a", replies: [oldReply], decisionsSnapshot: emptyDecisionSnapshot});
  assert.equal(runtime.snapshot().unread, 0);

  runtime.setPermission("authorized");
  runtime.setPreferences({systemAlerts: true, replyAlerts: true});
  const first = runtime.apply({scope: "pair-a", replies: [reply, withGUID], decisionsSnapshot: emptyDecisionSnapshot});
  assert.equal(first.unread, 1);
  assert.equal(events.filter((event) => (event as {type?: string}).type === "alert").length, 1);

  const afterReloadEvents: unknown[] = [];
  const restored = new DesktopAttentionRuntime({...options, sendNative: (event: unknown) => afterReloadEvents.push(event)});
  restored.setPermission("authorized");
  assert.equal(restored.apply({scope: "pair-a", replies: [withGUID], decisionsSnapshot: emptyDecisionSnapshot}).unread, 1);
  assert.equal(afterReloadEvents.filter((event) => (event as {type?: string}).type === "alert").length, 0);
  const authorized = {scope: "pair-a", available: true, routes: ["instinct"], decisions: []};
  assert.deepEqual(restored.resolveNotification(fixtureID(1), authorized), {page: "Chat", route: "instinct"});
  assert.equal(restored.resolveNotification(fixtureID(1), {...authorized, available: false}), null);

  assert.equal(restored.markVisible({scope: "pair-a", replies: [withGUID], visible: false, active: true}).unread, 1);
  assert.equal(restored.markVisible({scope: "pair-a", replies: [withGUID], visible: true, active: false}).unread, 1);
  assert.equal(restored.markVisible({scope: "pair-a", replies: [withGUID], visible: true, active: true}).unread, 0);
  assert.equal(restored.resolveNotification(fixtureID(1), authorized), null);
});

test("desktop attention requests OS permission only after opt-in and keeps in-app badge when denied", () => {
  const storage = new MemoryStorage();
  const events: unknown[] = [];
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: (event: unknown) => events.push(event), createID: () => fixtureID(100)});
  assert.equal(events.some((event) => (event as {type?: string}).type === "permission_request"), false);
  runtime.setPreferences({systemAlerts: true, replyAlerts: true});
  assert.equal(events.filter((event) => (event as {type?: string}).type === "permission_request").length, 1);
  runtime.setPermission("denied");
  runtime.apply({scope: "pair-a", replies: [oldReply], decisionsSnapshot: emptyDecisionSnapshot});
  const state = runtime.apply({scope: "pair-a", replies: [{route: "instinct", guid: "new-guid"}]});
  assert.equal(state.unread, 1);
  assert.equal(state.badge, 1);
  assert.equal(events.filter((event) => (event as {type?: string}).type === "alert").length, 0);
  runtime.setPreferences({dockBadge: false});
  assert.equal(runtime.snapshot().unread, 1);
  assert.equal(runtime.snapshot().badge, 1);
  const nativeState = events.filter((event) => (event as {type?: string}).type === "state").at(-1) as {badge?: number; dockBadge?: boolean};
  assert.equal(nativeState.badge, 1);
  assert.equal(nativeState.dockBadge, false);
  runtime.setPreferences({systemAlerts: false});
  runtime.setPreferences({systemAlerts: true});
  assert.equal(events.filter((event) => (event as {type?: string}).type === "permission_request").length, 1);
});

test("a removed decision notification cannot route to a different current decision", () => {
  const storage = new MemoryStorage();
  const events: Array<{type?: string; id?: string; category?: string}> = [];
  let nextID = 0;
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: (event) => events.push(event), createID: () => fixtureID(++nextID)});
  runtime.setPermission("authorized");
  runtime.setPreferences({systemAlerts: true, decisionAlerts: true});
  const decision = (number: number, head: string) => ({workflow: "review", repository: "example/repo",
    number, head, actionable: true});
  runtime.apply({scope: "pair-a", decisionsSnapshot: []});
  runtime.apply({scope: "pair-a", decisionsSnapshot: [decision(1, "head-a")]});
  const decisionA = events.find((event) => event.type === "alert" && event.category === "decision")!.id!;
  runtime.apply({scope: "pair-a", decisionsSnapshot: [decision(1, "head-a"), decision(2, "head-b")]});
  const decisionB = events.filter((event) => event.type === "alert" && event.category === "decision").at(-1)!.id!;
  assert.notEqual(decisionA, decisionB);
  const decisionKeyB = '["review","example/repo","2","head-b"]';
  runtime.apply({scope: "pair-a", decisionsSnapshot: [decision(2, "head-b")]});
  const current = {scope: "pair-a", available: true, routes: [], decisions: [decisionKeyB]};
  assert.equal(runtime.resolveNotification(decisionA, current), null);
  assert.deepEqual(runtime.resolveNotification(decisionB, current), {page: "Queue", key: decisionKeyB});
  assert.equal(runtime.resolveNotification(decisionB, {...current, scope: "pair-b"}), null);
  runtime.setScope("pair-b");
  assert.equal(runtime.snapshot().decisions, 0);
  assert.equal(runtime.resolveNotification(decisionB, {...current, scope: "pair-a"}), null);
});

test("separate reply alerts on one route share the native coalescing key", () => {
  const storage = new MemoryStorage();
  const events: Array<{type?: string; id?: string; coalesceID?: string; category?: string}> = [];
  let nextID = 0;
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: (event) => events.push(event), createID: () => fixtureID(++nextID)});
  runtime.apply({scope: "pair-a", replies: [oldReply]});
  runtime.setPermission("authorized");
  runtime.setPreferences({systemAlerts: true, replyAlerts: true});
  runtime.apply({scope: "pair-a", replies: [
    {route: "instinct", guid: "reply-a"}, {route: "instinct", guid: "reply-b"},
  ]});
  const alerts = events.filter((event) => event.type === "alert" && event.category === "reply");
  assert.equal(alerts.length, 2);
  assert.notEqual(alerts[0].id, alerts[1].id);
  assert.equal(alerts[0].coalesceID, alerts[1].coalesceID);
});

test("receipt turn aliases coalesce with the later physical thread GUID and its retraction", () => {
  const storage = new MemoryStorage();
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: () => {}, createID: () => fixtureID(200)});
  const turn = "30000000-0000-4000-8000-000000000001";
  const receiptReplyID = turn + ":reply";
  runtime.apply({scope: "pair-a", replies: []});
  runtime.apply({scope: "pair-a", replies: [{route: "instinct", turn}]});
  assert.equal(runtime.snapshot().unread, 1);
  const receiptState = JSON.parse(storage.values.get("mairon.desktop.attention.index.v1")!).state;
  assert.equal(receiptState.replies[JSON.stringify(["instinct", "guid", receiptReplyID])], undefined);

  const physicalGuid = "40000000-0000-4000-8000-000000000001";
  runtime.apply({scope: "pair-a", replies: [{route: "instinct", turn, guid: physicalGuid}]});
  assert.equal(runtime.snapshot().unread, 1);
  const state = JSON.parse(storage.values.get("mairon.desktop.attention.index.v1")!).state;
  assert.deepEqual(Object.keys(state.replies), [JSON.stringify(["instinct", "guid", physicalGuid])]);

  assert.equal(runtime.apply({scope: "pair-a", replies: [{route: "instinct", turn, guid: physicalGuid, retracted: true}]}).unread, 0);
});

test("fresh replies count on Queue and clear only after Chat is active and visible", () => {
  const runtime = new DesktopAttentionRuntime({storage: new MemoryStorage(), generation: fixtureGeneration, scope: "pair-a",
    sendNative: () => {}, createID: () => fixtureID(300)});
  runtime.apply({scope: "pair-a", replies: []});
  const reply = {route: "instinct", guid: "50000000-0000-4000-8000-000000000001"};
  assert.equal(runtime.apply({scope: "pair-a", replies: [reply]}).unread, 1);
  assert.equal(runtime.markVisible({scope: "pair-a", replies: [reply], visible: true, active: false}).unread, 1);
  assert.equal(runtime.markVisible({scope: "pair-a", replies: [reply], visible: false, active: true}).unread, 1);
  assert.equal(runtime.markVisible({scope: "pair-a", replies: [reply], visible: true, active: true}).unread, 0);
});

test("route membership changes keep shared route counts and clear a disjoint binding", () => {
  const storage = new MemoryStorage();
  const events: Array<{type?: string; scope?: string}> = [];
  const routeA = "6000000000000000000000000000000000000000000000000000000000000001";
  const routeB = "6000000000000000000000000000000000000000000000000000000000000002";
  const routeC = "6000000000000000000000000000000000000000000000000000000000000003";
  const routeD = "6000000000000000000000000000000000000000000000000000000000000004";
  const initialRoutes = [routeA, routeB];
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: JSON.stringify(initialRoutes),
    sendNative: (event) => events.push(event), createID: () => fixtureID(400)});
  runtime.apply({scope: JSON.stringify(initialRoutes), replies: [], decisionsSnapshot: []});
  runtime.apply({scope: JSON.stringify(initialRoutes), replies: [
    {route: routeA, guid: "retired-route-reply"}, {route: routeB, guid: "shared-route-reply"},
  ], decisionsSnapshot: [{workflow: "review", repository: "example/repo", number: 7, head: "head-7", actionable: true}]});
  assert.equal(runtime.snapshot().unread, 2);
  assert.equal(runtime.snapshot().decisions, 1);

  const nextRoutes = [routeB, routeC];
  const nextScope = JSON.stringify(nextRoutes);
  runtime.setScope(nextScope, nextRoutes);
  assert.equal(runtime.snapshot().unread, 1);
  assert.equal(runtime.snapshot().decisions, 1);
  assert.equal(runtime.snapshot().badge, 2);
  const nextReply = {route: routeB, guid: "shared-route-reply"};
  assert.equal(runtime.markVisible({scope: nextScope, replies: [nextReply], visible: true, active: true}).unread, 0);
  assert.ok(events.some((event) => event.type === "clear" && event.scope === JSON.stringify(initialRoutes)));

  runtime.setScope(JSON.stringify([routeD]), [routeD]);
  assert.equal(runtime.snapshot().unread, 0);
  assert.equal(runtime.snapshot().decisions, 0);
});

test("visible geometry reads tall replies only when they cover half the viewport", () => {
  const viewport = {left: 0, right: 1000, top: 0, bottom: 800};
  const root = {...viewport};
  assert.equal(isSufficientlyVisible({left: 0, right: 1000, top: 0, bottom: 3000}, root, viewport), true);
  assert.equal(isSufficientlyVisible({left: 0, right: 1000, top: -2900, bottom: 100}, root, viewport), false);
  assert.equal(isSufficientlyVisible({left: 0, right: 1000, top: 0, bottom: 200},
    {left: 0, right: 1000, top: 0, bottom: 100}, viewport), true);
});

test("observer threshold reaches meaningful visibility for a 3174px reply row", () => {
  const viewport = {left: 0, right: 1000, top: 177, bottom: 623};
  const item = {left: 0, right: 1000, top: 603, bottom: 3777};
  const threshold = minimumReadIntersectionRatio(item, viewport, viewport);
  const thresholds = readIntersectionThresholds([item], viewport, viewport);
  const initialRatio = 20 / 3174;
  const meaningfulRatio = 446 / 3174;
  assert.ok(initialRatio < threshold);
  assert.ok(meaningfulRatio > threshold);
  assert.deepEqual(thresholds, [0, threshold]);
  assert.equal(isSufficientlyVisible({...item, top: 603}, viewport, viewport), false);
  assert.equal(isSufficientlyVisible({...item, top: 177}, viewport, viewport), true);
});

test("narrow 113px by 3443px replies use viewport-bounded visibility thresholds", () => {
  const viewport = {left: 0, right: 780, top: 0, bottom: 446};
  const narrowTallReply = {left: 0, right: 113, top: 0, bottom: 3443};
  const threshold = minimumReadIntersectionRatio(narrowTallReply, viewport, viewport);
  assert.ok(threshold < 0.5);
  assert.equal(isSufficientlyVisible(narrowTallReply, viewport, viewport), true);
  assert.equal(isSufficientlyVisible({...narrowTallReply, top: 436}, viewport, viewport), false);
});

test("pending-to-replied same-length lane updates change receipt observer version", () => {
  const pending = [{id: "turn-a", state: "pending"}];
  const replied = [{id: "turn-a", state: "replied", replyId: "turn-a:reply", reply: "Reply arrived"}];
  assert.equal(pending.length, replied.length);
  assert.notEqual(attentionReceiptSignature(pending), attentionReceiptSignature(replied));
});

test("an already-visible fresh reply is read before alert generation while offscreen replies alert", () => {
  const storage = new MemoryStorage();
  const events: Array<{type?: string}> = [];
  const runtime = new DesktopAttentionRuntime({storage, generation: fixtureGeneration, scope: "pair-a",
    sendNative: (event) => events.push(event), createID: () => fixtureID(500)});
  runtime.apply({scope: "pair-a", replies: []});
  runtime.setPermission("authorized");
  runtime.setPreferences({systemAlerts: true});
  const visible = {route: "instinct", guid: "70000000-0000-4000-8000-000000000001", read: true};
  assert.equal(runtime.apply({scope: "pair-a", replies: [visible]}).unread, 0);
  assert.equal(events.filter((event) => event.type === "alert").length, 0);
  const offscreen = {route: "instinct", guid: "70000000-0000-4000-8000-000000000002"};
  assert.equal(runtime.apply({scope: "pair-a", replies: [offscreen]}).unread, 1);
  assert.equal(events.filter((event) => event.type === "alert").length, 1);
});
