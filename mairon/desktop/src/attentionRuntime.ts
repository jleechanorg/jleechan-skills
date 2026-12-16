import { Attention } from "./attention.ts";
import type { Decision, Reply } from "./attention.ts";

const INDEX_KEY = "mairon.desktop.attention.index.v1";
const PREFERENCES_KEY = "mairon.desktop.attention.preferences.v1";

export type AttentionPermission = "notDetermined" | "denied" | "authorized";
export type AttentionPreferences = {
  dockBadge: boolean;
  replyAlerts: boolean;
  decisionAlerts: boolean;
  systemAlerts: boolean;
};
export type AttentionSnapshot = {
  unread: number;
  decisions: number;
  badge: number;
  preferences: AttentionPreferences;
  permission: AttentionPermission;
};
export type NativeAttentionEvent =
  | { version: 1; generation: string; scope: string; type: "state"; unread: number; decisions: number; badge: number; dockBadge: boolean; replyAlerts: boolean; decisionAlerts: boolean; systemAlerts: boolean }
  | { version: 1; generation: string; scope: string; type: "alert"; id: string; coalesceID: string; category: "reply" | "decision" }
  | { version: 1; generation: string; scope: string; type: "test_alert"; id: string; coalesceID: string }
  | { version: 1; generation: string; scope: string; type: "cancel"; coalesceID: string }
  | { version: 1; generation: string; scope: string; type: "permission_request" }
  | { version: 1; generation: string; scope: string; type: "open_settings" }
  | { version: 1; generation: string; scope: string; type: "clear" }
  | { version: 1; generation: string; scope: string; type: "ready" }
  | { version: 1; generation: string; scope: string; type: "read" };

type StoragePort = Pick<Storage, "getItem" | "setItem" | "removeItem">;
type Category = "reply" | "decision";
type NotificationTarget = {scope: string; category: Category; key: string; route: string};
export type AttentionAuthorization = {
  scope: string;
  available: boolean;
  routes: readonly string[];
  decisions: readonly string[];
};
export type AttentionContext = AttentionAuthorization;
export type ChatAttentionContext = Omit<AttentionContext, "decisions">;
export type AttentionUpdate = {scope: string; stale?: boolean; suppressAlerts?: boolean; replies?: Reply[]};

export const attentionDecisionKey = (decision: Decision) =>
  JSON.stringify([decision.workflow, decision.repository, String(decision.number), decision.head]);
type AttentionIndex = {
  version: 1;
  scope: string;
  state: unknown;
  notificationTargets: Record<string, NotificationTarget>;
  coalesceIDs: Record<string, string>;
};
const DEFAULT_PREFERENCES: AttentionPreferences = {
  dockBadge: true,
  replyAlerts: true,
  decisionAlerts: true,
  systemAlerts: false,
};
const isRecord = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === "object" && !Array.isArray(value);

function readPreferences(storage: StoragePort): AttentionPreferences {
  try {
    const saved: unknown = JSON.parse(storage.getItem(PREFERENCES_KEY) ?? "null");
    if (!isRecord(saved)) return {...DEFAULT_PREFERENCES};
    return {
      dockBadge: typeof saved.dockBadge === "boolean" ? saved.dockBadge : DEFAULT_PREFERENCES.dockBadge,
      replyAlerts: typeof saved.replyAlerts === "boolean" ? saved.replyAlerts : DEFAULT_PREFERENCES.replyAlerts,
      decisionAlerts: typeof saved.decisionAlerts === "boolean" ? saved.decisionAlerts : DEFAULT_PREFERENCES.decisionAlerts,
      systemAlerts: typeof saved.systemAlerts === "boolean" ? saved.systemAlerts : DEFAULT_PREFERENCES.systemAlerts,
    };
  } catch { return {...DEFAULT_PREFERENCES}; }
}

function scopedRoutes(scope: string): string[] | null {
  try {
    const value: unknown = JSON.parse(scope);
    return Array.isArray(value) && value.every((route) => typeof route === "string") ? value : null;
  } catch { return null; }
}

export class DesktopAttentionRuntime {
  private attention = new Attention();
  private scope: string;
  private preferences: AttentionPreferences;
  private permission: AttentionPermission = "notDetermined";
  private notificationTargets: Record<string, NotificationTarget> = {};
  private coalesceIDs: Record<string, string> = {};
  private readonly options: {
    storage: StoragePort;
    generation: string;
    scope: string;
    sendNative: (event: NativeAttentionEvent) => void;
    createID?: () => string;
  };

  constructor(options: {
    storage: StoragePort;
    generation: string;
    scope: string;
    sendNative: (event: NativeAttentionEvent) => void;
    createID?: () => string;
  }) {
    this.options = options;
    this.preferences = readPreferences(options.storage);
    this.scope = options.scope || this.readSavedScope();
    if (this.scope) this.restoreIndex(this.scope);
  }

  private readSavedScope(): string {
    try {
      const value: unknown = JSON.parse(this.options.storage.getItem(INDEX_KEY) ?? "null");
      return isRecord(value) && value.version === 1 && typeof value.scope === "string"
        ? value.scope : "";
    } catch { return ""; }
  }

  private restoreIndex(scope: string): void {
    try {
      const saved: unknown = JSON.parse(this.options.storage.getItem(INDEX_KEY) ?? "null");
      if (isRecord(saved) && saved.version === 1 && saved.scope === scope && isRecord(saved.state)) {
        this.attention = new Attention(saved.state as ConstructorParameters<typeof Attention>[0]);
        if (isRecord(saved.notificationTargets)) this.notificationTargets = this.validTargets(saved.notificationTargets);
        if (isRecord(saved.coalesceIDs)) this.coalesceIDs = this.validCoalesceIDs(saved.coalesceIDs);
      } else if (isRecord(saved) && typeof saved.scope === "string" && saved.scope !== scope) {
        if (saved.scope) this.options.sendNative({version: 1, generation: this.options.generation, scope: saved.scope, type: "clear"});
      }
    } catch {
      this.options.storage.removeItem(INDEX_KEY);
    }
  }

  snapshot(): AttentionSnapshot {
    const state = this.attention.state;
    const unread = Object.values(state.replies).filter((row) => row.unread).length;
    const decisions = state.decisions.length;
    return {
      unread,
      decisions,
      badge: Math.min(99, unread + decisions),
      preferences: {...this.preferences},
      permission: this.permission,
    };
  }

  get currentScope(): string { return this.scope; }

  synchronize(): void { this.publish(); }

  setScope(scope: string, routes?: readonly string[]): AttentionSnapshot {
    if (scope === this.scope) return this.snapshot();
    const previousRoutes = scopedRoutes(this.scope);
    const nextRoutes = routes ? [...routes] : scopedRoutes(scope);
    const sharedRoute = previousRoutes?.some((route) => nextRoutes?.includes(route)) ?? false;
    if (this.scope) this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "clear"});
    if (sharedRoute && nextRoutes) {
      this.scope = scope;
      this.attention.retainRoutes(scope, nextRoutes);
      // Native clears the old scope's notifications. Keep counts and decisions, then
      // let future fresh events establish new notification attempts in this scope.
      this.notificationTargets = {};
      this.coalesceIDs = {};
      this.persist();
      this.publish();
      return this.snapshot();
    }
    this.scope = scope;
    this.attention = new Attention();
    this.notificationTargets = {};
    this.coalesceIDs = {};
    if (scope) this.restoreIndex(scope);
    else this.options.storage.removeItem(INDEX_KEY);
    this.publish();
    return this.snapshot();
  }

  apply(input: {scope: string; stale?: boolean; suppressAlerts?: boolean; replies?: Reply[]; decisionsSnapshot?: Decision[]}): AttentionSnapshot {
    if (input.stale && input.scope !== this.scope) return this.snapshot();
    if (!input.stale && input.scope !== this.scope) {
      if (this.scope) this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "clear"});
      this.attention = new Attention();
      this.notificationTargets = {};
      this.coalesceIDs = {};
      this.scope = input.scope;
    }
    const before = JSON.parse(JSON.stringify(this.attention.state)) as typeof this.attention.state;
    const result = this.attention.apply(input);
    this.pruneTargets();
    this.persist();
    if (!input.stale && !input.suppressAlerts && result.alerts > 0 && this.permission === "authorized" && this.preferences.systemAlerts) {
      for (const target of this.newAlertTargets(before, this.attention.state)) {
        if (target.category === "reply" && !this.preferences.replyAlerts) continue;
        if (target.category === "decision" && !this.preferences.decisionAlerts) continue;
        const targetKey = this.targetKey(target);
        const existingID = Object.entries(this.notificationTargets).find(([, saved]) => this.targetKey(saved) === targetKey)?.[0];
        const id = existingID ?? this.newID();
        const group = target.category + ":" + target.route;
        const coalesceID = this.coalesceIDs[group] ?? this.newID();
        this.notificationTargets[id] = target;
        this.coalesceIDs[group] = coalesceID;
        this.persist(); // Target and attempt IDs are durable before native scheduling starts.
        this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "alert", id, coalesceID, category: target.category});
      }
    }
    this.publish();
    return this.snapshot();
  }

  markVisible(input: {scope: string; replies: Reply[]; visible: boolean; active: boolean}): AttentionSnapshot {
    if (!input.visible || !input.active) return this.snapshot();
    return this.apply({scope: input.scope, replies: input.replies.map((reply) => ({...reply, read: true}))});
  }

  resolveNotification(id: string, authorization: AttentionAuthorization): {page: "Chat"; route: string} | {page: "Queue"; key: string} | null {
    const target = this.notificationTargets[id];
    if (!target || !authorization.available || target.scope !== this.scope || authorization.scope !== this.scope) return null;
    if (target.category === "reply") {
      const row = this.attention.state.replies[this.resolveReplyKey(target.key)];
      return authorization.routes.includes(target.route) && row?.unread && !row.retracted
        ? {page: "Chat", route: target.route} : null;
    }
    return this.attention.state.decisions.includes(target.key) && authorization.decisions.includes(target.key)
      ? {page: "Queue", key: target.key} : null;
  }

  setPermission(permission: AttentionPermission): AttentionSnapshot {
    this.permission = permission;
    this.publish();
    return this.snapshot();
  }

  testNotification(): void {
    if (!this.scope || !this.preferences.systemAlerts || this.permission !== "authorized") return;
    this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope,
      type: "test_alert", id: this.newID(), coalesceID: this.newID()});
  }

  openSystemSettings(): void {
    if (this.scope) this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "open_settings"});
  }

  setPreferences(changes: Partial<AttentionPreferences>): AttentionSnapshot {
    const requestPermission = !this.preferences.systemAlerts && changes.systemAlerts === true &&
      this.permission === "notDetermined";
    this.preferences = {...this.preferences, ...changes};
    try { this.options.storage.setItem(PREFERENCES_KEY, JSON.stringify(this.preferences)); }
    catch { /* In-app counts still work when local preferences cannot be saved. */ }
    this.publish();
    if (requestPermission) {
      this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "permission_request"});
    }
    return this.snapshot();
  }

  clearBinding(): void {
    if (this.scope) this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "clear"});
    this.options.storage.removeItem(INDEX_KEY);
    this.attention = new Attention();
    this.notificationTargets = {};
    this.coalesceIDs = {};
    this.scope = "";
    this.publish();
  }

  private newAlertTargets(before: typeof this.attention.state, after: typeof this.attention.state): NotificationTarget[] {
    const oldUnread = new Set(Object.entries(before.replies).filter(([, row]) => row.unread).map(([id]) => id));
    const targets: NotificationTarget[] = [];
    for (const [key, row] of Object.entries(after.replies)) {
      if (!row.unread || oldUnread.has(key)) continue;
      const parts = this.keyParts(key);
      if (parts && parts.length === 3) targets.push({scope: this.scope, category: "reply", key, route: parts[0]});
    }
    const oldDecisions = new Set(before.seenDecisions);
    for (const key of after.seenDecisions) {
      if (oldDecisions.has(key) || !after.decisions.includes(key)) continue;
      const parts = this.keyParts(key);
      if (parts && parts.length === 4) targets.push({scope: this.scope, category: "decision", key, route: JSON.stringify(parts.slice(0, 3))});
    }
    return targets;
  }

  private newID(): string { return this.options.createID?.() ?? crypto.randomUUID(); }
  private targetKey(target: NotificationTarget): string { return JSON.stringify([target.scope, target.category, target.key]); }
  private keyParts(key: string): string[] | null {
    try {
      const value: unknown = JSON.parse(key);
      return Array.isArray(value) && value.every((item) => typeof item === "string") ? value : null;
    } catch { return null; }
  }
  private resolveReplyKey(key: string): string {
    const seen = new Set<string>();
    let current = key;
    while (this.attention.state.aliases[current] && !seen.has(current)) {
      seen.add(current);
      current = this.attention.state.aliases[current];
    }
    return current;
  }
  private validTargets(value: Record<string, unknown>): Record<string, NotificationTarget> {
    const result: Record<string, NotificationTarget> = {};
    for (const [id, raw] of Object.entries(value)) {
      if (!/^[0-9a-f-]{36}$/i.test(id) || !isRecord(raw) || raw.scope !== this.scope ||
          typeof raw.key !== "string" || raw.key.length > 2048 || typeof raw.route !== "string" || raw.route.length > 1024 ||
          (raw.category !== "reply" && raw.category !== "decision")) continue;
      result[id] = {scope: raw.scope, category: raw.category, key: raw.key, route: raw.route};
    }
    return result;
  }
  private validCoalesceIDs(value: Record<string, unknown>): Record<string, string> {
    const result: Record<string, string> = {};
    for (const [key, id] of Object.entries(value)) {
      if (key.length <= 1100 && typeof id === "string" && /^[0-9a-f-]{36}$/i.test(id)) result[key] = id;
    }
    return result;
  }
  private pruneTargets(): void {
    const canceled = new Set<string>();
    for (const [id, target] of Object.entries(this.notificationTargets)) {
      let active = false;
      if (target.category === "reply") {
        const row = this.attention.state.replies[this.resolveReplyKey(target.key)];
        active = Boolean(row?.unread && !row.retracted);
      } else active = this.attention.state.decisions.includes(target.key);
      if (active) continue;
      delete this.notificationTargets[id];
      const group = target.category + ":" + target.route;
      if (!Object.values(this.notificationTargets).some((other) => other.category + ":" + other.route === group)) {
        const coalesceID = this.coalesceIDs[group];
        if (coalesceID) canceled.add(coalesceID);
        delete this.coalesceIDs[group];
      }
    }
    for (const coalesceID of canceled) {
      this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "cancel", coalesceID});
    }
  }

  private persist(): void {
    const index: AttentionIndex = {
      version: 1,
      scope: this.scope,
      state: this.attention.state,
      notificationTargets: this.notificationTargets,
      coalesceIDs: this.coalesceIDs,
    };
    try { this.options.storage.setItem(INDEX_KEY, JSON.stringify(index)); }
    catch { /* Native badge and this session remain useful without persistence. */ }
  }

  private publish(): void {
    const state = this.snapshot();
    this.options.sendNative({version: 1, generation: this.options.generation, scope: this.scope, type: "state",
      unread: state.unread, decisions: state.decisions, badge: state.badge,
      dockBadge: state.preferences.dockBadge, replyAlerts: state.preferences.replyAlerts,
      decisionAlerts: state.preferences.decisionAlerts, systemAlerts: state.preferences.systemAlerts});
  }
}
