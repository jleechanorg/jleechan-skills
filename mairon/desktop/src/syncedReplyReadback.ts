import { parseThreadPage, type ThreadItem } from "./chatState.ts";

// scripts/mairon_thread_provenance.py: TranscriptProof.scope/proof, CONTRACT,
// MAX_SCOPE_ASSOCIATIONS, _OPAQUE and _valid_claim define this wire authority.
// A logical edge or a local pending row cannot manufacture provider identity.
const LANE = "instinct";
const CONTRACT = "scope-receipts-v1";
const MAX_RECEIPTS = 2048;
const GUID = /^[A-Za-z0-9][A-Za-z0-9:._-]{0,255}$/; // 1–256 characters in _OPAQUE
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
// Both proof seals and mairon_chat.py's lane_revision are SHA-256 HMAC hex.
// Match that exact 64-character authority, not a separate 128-character cap.
const SEAL = /^[a-f0-9]{64}$/;
const MAX_EDGES = 50; // scripts/mairon_chat.py: logical_reply_snapshot emits edges[:50].

const scopeKeys = ["lane", "account", "conversation", "epoch", "revision", "pairingGeneration", "provenanceBinding"] as const;
type Scope = Readonly<Record<(typeof scopeKeys)[number], string> & { lane: typeof LANE }>;
type ReplyKind = "message_id" | "reply_id";
type ReplyTarget = Readonly<{ lane: typeof LANE; kind: ReplyKind; id: string }>;
export type NegotiatedReadback = Readonly<{
  scope: Scope; request: string; mode: "newest" | "after" | "before"; transcriptContract: string;
}>;
type Binding = Readonly<{ guid: string; turnId: string; kind: ReplyKind; id: string }>;
type Display = Readonly<{
  scope: Scope | null; threadedReplies: boolean; newestRequest: string;
  rows: readonly ThreadItem[]; withdrawnGUIDs: readonly string[];
}>;
type Projection = Readonly<{
  topLevel: readonly ThreadItem[];
  childrenByParent: ReadonlyMap<string, readonly ThreadItem[]>;
  replyTargets: ReadonlyMap<string, ReplyTarget>;
}>;

const object = (value: unknown): Record<string, unknown> | null =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
const uuid = (value: unknown): value is string => typeof value === "string" && UUID.test(value);
const guid = (value: unknown): value is string => typeof value === "string" && GUID.test(value);
const seal = (value: unknown): boolean => typeof value === "string" && SEAL.test(value);
const kind = (value: unknown): value is ReplyKind => value === "message_id" || value === "reply_id";
const key = (turnId: string, k: ReplyKind) => `${k}:${turnId}`;
// The producer rejects turn GUIDs before building same-row receipts.
const isSyntheticTurnGuid = (value: string) => value.startsWith("turn:");
const targetId = (turnId: string, k: ReplyKind) => k === "reply_id" ? `${turnId}:reply` : turnId;
function sameScope(a: Scope, b: Scope): boolean {
  return !!a && !!b && a.lane === LANE && seal(a.revision) && seal(a.provenanceBinding) &&
    scopeKeys.every(k => typeof a[k] === "string" && a[k] !== "" && a[k] === b[k]);
}
function sameReceipt(a: NegotiatedReadback, b: NegotiatedReadback): boolean {
  return !!a && !!b && a.mode === "newest" && b.mode === a.mode && typeof a.request === "string" &&
    a.request !== "" && b.request === a.request && a.transcriptContract === CONTRACT &&
    b.transcriptContract === CONTRACT && sameScope(a.scope, b.scope);
}
function add(counts: Map<string, number>, value: string): void {
  counts.set(value, (counts.get(value) ?? 0) + 1);
}
function flat(rows: readonly ThreadItem[]): Projection {
  return { topLevel: rows, childrenByParent: new Map(), replyTargets: new Map() };
}

function snapshot(raw: unknown, scope: Scope) {
  const page = object(raw);
  if (!page || page.stale !== false || page.reset !== false || page.epoch !== scope.epoch) return null;
  const proof = object(page.transcript_proof), bound = object(proof?.scope);
  const links = object(page.app_reply_links);
  if (Array.isArray(links?.issued) && links.issued.length > MAX_RECEIPTS) return null;
  const issued = Array.isArray(links?.issued) ? links.issued : [];
  if (!proof || proof.contract !== CONTRACT || !bound || bound.binding !== scope.provenanceBinding ||
      bound.destination !== scope.lane || bound.epoch !== scope.epoch ||
      !Array.isArray(proof.same_row_receipts) || proof.same_row_receipts.length > MAX_RECEIPTS ||
      !links || links.revision !== scope.revision || !Array.isArray(links.edges) || links.edges.length > MAX_EDGES) return null;

  // Parse the proof once. Canonical lowercase is required by _valid_claim;
  // changing case before identity checks would silently reinterpret receipts.
  const claims: { identity: string; binding: Binding; seal: string }[] = [];
  const byIdentity = new Map<string, number>(), byGUID = new Map<string, number>(), bySeal = new Map<string, number>();
  const issuedIDs = new Map<string, number>();
  for (const candidate of issued) {
    const e = object(candidate);
    if (!e || !uuid(e.logical_id) || (e.kind !== "message_id" && e.kind !== "reply_id") ||
        typeof e.id !== "string" || e.id !== targetId(e.logical_id, e.kind)) return null;
    add(issuedIDs, key(e.logical_id, e.kind) + "=" + e.id);
  }
  for (const candidate of proof.same_row_receipts) {
    const e = object(candidate);
    if (!e || !uuid(e.logical_id) || !guid(e.canonical_guid) ||
        typeof e.receipt !== "string" || !seal(e.receipt) || (e.direction !== "in" && e.direction !== "out")) return null;
    if (isSyntheticTurnGuid(e.canonical_guid)) continue;
    const k = e.direction === "in" ? "reply_id" : "message_id";
    const identity = key(e.logical_id, k);
    const binding = { guid: e.canonical_guid, turnId: e.logical_id, kind: k, id: targetId(e.logical_id, k) } as const;
    add(byIdentity, identity); add(byGUID, binding.guid); add(bySeal, e.receipt);
    claims.push({ identity, binding, seal: e.receipt });
  }
  let rows;
  try {
    rows = parseThreadPage(page).items;
  } catch {
    // The shared thread parser rejected the envelope. Keep rendered rows flat
    // and revoke capabilities; never log transcript data from this path.
    return null;
  }
  return { rows, edges: links.edges.map(object), bindings: claims.filter(e =>
    byIdentity.get(e.identity) === 1 && byGUID.get(e.binding.guid) === 1 && bySeal.get(e.seal) === 1 &&
    issuedIDs.get(e.identity + "=" + e.binding.id) === 1).map(e => e.binding) };
}

function rowMatches(row: ThreadItem | undefined, b: Binding): boolean {
  const turn = row?.turn;
  if (!row || row.origin !== (b.kind === "message_id" ? "mairon" : "external") ||
      row.retracted || !turn || (turn.state !== "pending" && turn.state !== "replied")) return false;
  return b.kind === "message_id"
    ? row.from_me && turn.id === b.turnId && !turn.answers
    : !row.from_me && turn.state === "replied" && turn.id === null && turn.answers === b.turnId;
}

type LocalBinding = Binding & Readonly<{ scope: Scope; request: string }>;
function project(display: Display, raw: unknown, receipt: NegotiatedReadback, local?: readonly LocalBinding[]): Projection {
  const { rows, scope, newestRequest } = display;
  if (!scope || display.threadedReplies !== true ||
      !sameReceipt({ ...receipt, scope, request: newestRequest }, receipt)) return flat(rows);
  const proof = snapshot(raw, scope);
  if (!proof) return flat(rows);
  const pageRows = new Map(proof.rows.map(row => [row.guid, row]));
  const visible = new Map<string, ThreadItem | undefined>();
  for (const row of rows) visible.set(row.guid, visible.has(row.guid) ? undefined : row);
  const withdrawn = new Set(display.withdrawnGUIDs);

  // The pure caller may supply its own local bindings. They only narrow proof;
  // the authenticated adapter already gets its candidates from the snapshot.
  const scoped = new Map<string, LocalBinding>();
  const localGUIDs = new Map<string, number>(), localTargets = new Map<string, number>();
  for (const b of local ?? []) {
    if (!sameScope(scope, b.scope) || b.request !== newestRequest || !uuid(b.turnId) || !kind(b.kind) ||
        !guid(b.guid) || isSyntheticTurnGuid(b.guid)) continue;
    const id = key(b.turnId, b.kind);
    add(localGUIDs, b.guid); add(localTargets, id);
    scoped.set(id, b);
  }
  const verified = new Map<string, Binding>();
  const replyTargets = new Map<string, ReplyTarget>();
  for (const b of proof.bindings) {
    const id = key(b.turnId, b.kind), supplied = scoped.get(id);
    if (local && (supplied?.guid !== b.guid || supplied.id !== b.id ||
        localGUIDs.get(b.guid) !== 1 || localTargets.get(id) !== 1)) continue;
    if (withdrawn.has(b.guid) || !rowMatches(visible.get(b.guid), b) || !rowMatches(pageRows.get(b.guid), b)) continue;
    verified.set(id, b);
    replyTargets.set(b.guid, { lane: LANE, kind: b.kind, id: b.id });
  }

  const occurrences = new Map<string, number>();
  for (const e of proof.edges) if (uuid(e?.child_id)) add(occurrences, e.child_id);
  const links = new Map<string, { child: Binding; parent: Binding }>();
  for (const e of proof.edges) {
    if (!e || !uuid(e.child_id) || !uuid(e.parent_id) || !kind(e.parent_kind) ||
        e.child_id === e.parent_id || occurrences.get(e.child_id) !== 1) continue;
    const child = verified.get(key(e.child_id, "message_id")), parent = verified.get(key(e.parent_id, e.parent_kind));
    if (child && parent) links.set(e.child_id, { child, parent });
  }
  const parentByChildGUID = new Map<string, string>();
  for (const [id, link] of links) {
    const visited = new Set<string>();
    let next: Binding | undefined = link.child;
    let cyclic = false;
    while (next?.kind === "message_id") {
      const identity = key(next.turnId, next.kind);
      if (visited.has(identity)) { cyclic = true; break; }
      visited.add(identity);
      const parent: Binding | undefined = links.get(next.turnId)?.parent;
      if (!parent) { next = undefined; break; }
      if (parent.kind === "reply_id") { next = undefined; break; }
      next = parent;
    }
    if (!cyclic) parentByChildGUID.set(link.child.guid, link.parent.guid);
  }
  const childrenByParent = new Map<string, ThreadItem[]>();
  for (const row of rows) {
    const parent = parentByChildGUID.get(row.guid);
    if (!parent) continue;
    const children = childrenByParent.get(parent);
    if (children) children.push(row);
    else childrenByParent.set(parent, [row]);
  }
  return { childrenByParent, replyTargets, topLevel: rows.filter(row => !parentByChildGUID.has(row.guid)) };
}

// Pure projection for a trusted caller; it does not authenticate the input.
// Use projectReadback at the transport boundary, never raw page JSON alone.
export function projectSyncedReplies(view: Display & Readonly<{
  receipt: NegotiatedReadback; rawPage: unknown; bindings: readonly LocalBinding[];
}>): Projection {
  return project(view, view.rawPage, view.receipt, view.bindings);
}

const pageProof: unique symbol = Symbol("verified reply page");
export type VerifiedReplyPage = Readonly<{ [pageProof]: true }>;
type AuthenticatedReply = Readonly<{ body: string; receipt: NegotiatedReadback }>;
type ReadAndVerify = (expected: NegotiatedReadback) => Promise<AuthenticatedReply | null>;
const verified = new WeakMap<VerifiedReplyPage, { page: Record<string, unknown>; receipt: NegotiatedReadback }>();

// The registered transport authenticates the response body and receipt together
// for this exact request, not from a cache, cursor or body-derived negotiation.
export async function readVerifiedReplyPage(expected: NegotiatedReadback, readAndVerify: ReadAndVerify): Promise<VerifiedReplyPage | null> {
  const request = Object.freeze({ ...expected, scope: Object.freeze({ ...expected.scope }) });
  if (!sameReceipt(request, request)) return null;
  let response;
  try {
    response = await readAndVerify(request);
  } catch {
    // Transport failure has no authenticated envelope. Do not mint a token.
    return null;
  }
  if (!response || typeof response.body !== "string" || !sameReceipt(request, response.receipt)) return null;
  let page;
  try {
    page = object(JSON.parse(response.body));
  } catch {
    // Reject malformed response bytes without logging the private payload.
    return null;
  }
  if (!page) return null;
  const token: VerifiedReplyPage = Object.freeze({ [pageProof]: true as const });
  verified.set(token, { page, receipt: request });
  return token;
}

export function projectReadback(input: Omit<Display, "scope"> & Readonly<{
  currentScope: Scope | null; verifiedPage: VerifiedReplyPage | null;
}>): Projection {
  const readback = input.verifiedPage && verified.get(input.verifiedPage);
  if (!readback) return flat(input.rows);
  return project({ ...input, scope: input.currentScope }, readback.page, readback.receipt);
}
