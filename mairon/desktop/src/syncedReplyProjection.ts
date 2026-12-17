import { parseThreadPage, type ThreadItem } from "./chatState.ts";

type ReplyKind = "message_id" | "reply_id";
type Scope = Readonly<{
  lane: "instinct"; account: string; conversation: string; epoch: string;
  revision: string; pairingGeneration: string; provenanceBinding: string;
}>;
type ReplyTarget = Readonly<{ lane: "instinct"; kind: ReplyKind; id: string }>;

// Integration must provide these from authenticated current-pairing readback, not
// fabricate them from /thread's turn refs or the logical edge snapshot.
type VerifiedRowBinding = Readonly<{
  guid: string; turnId: string; kind: ReplyKind; id: string; scope: Scope; request: string;
}>;
type ReplyView = Readonly<{
  scope: Scope | null;
  threadedReplies: boolean;
  newestRequest: string;
  // Set by the authenticated transport from the request negotiation, not the JSON page.
  receipt: { scope: Scope; request: string; mode: "newest" | "after" | "before"; transcriptContract: string };
  rawPage: unknown;
  rows: readonly ThreadItem[];
  bindings: readonly VerifiedRowBinding[];
  withdrawnGUIDs: readonly string[];
}>;
type Projection = Readonly<{
  topLevel: readonly ThreadItem[];
  childrenByParent: ReadonlyMap<string, readonly ThreadItem[]>;
  replyTargets: ReadonlyMap<string, ReplyTarget>;
}>;

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const PROOF_CONTRACT = "scope-receipts-v1";
const SEAL = /^[a-f0-9]{64}$/;
const GUID = /^[A-Za-z0-9][A-Za-z0-9:._-]{0,255}$/;
const keys = ["lane", "account", "conversation", "epoch", "revision", "pairingGeneration", "provenanceBinding"] as const;
const sameScope = (a: Scope, b: Scope) => a.lane === "instinct" &&
  keys.every(k => !!a[k] && a[k] === b[k]) && a.revision.length <= 128;
const object = (value: unknown): Record<string, unknown> | null =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
const replyKind = (v: unknown): v is ReplyKind => v === "message_id" || v === "reply_id";
const uuid = (v: unknown): v is string => typeof v === "string" && UUID.test(v);
const key = (id: string, kind: ReplyKind) => kind + ":" + id;
const placeholder = (guid: string) => guid.startsWith("turn:") || guid.startsWith("placeholder:");

function increment(counts: Map<string, number>, value: string): void {
  counts.set(value, (counts.get(value) ?? 0) + 1);
}

// The authenticated relay checks the seals with its private key. This function
// only consumes negotiated, same-response evidence; format alone does not
// authenticate a caller, a signature, or a Messages row.
function attestedRows(raw: Record<string, unknown>, scope: Scope): ReadonlyMap<string, string> | null {
  const proof = object(raw.transcript_proof);
  const bound = object(proof?.scope);
  if (!proof || proof.contract !== PROOF_CONTRACT || !SEAL.test(scope.provenanceBinding) ||
      !bound || bound.binding !== scope.provenanceBinding || bound.destination !== scope.lane ||
      bound.epoch !== scope.epoch || !Array.isArray(proof.same_row_receipts) ||
      proof.same_row_receipts.length > 2048) return null;

  const entries: { identity: string; guid: string; seal: string }[] = [];
  const byIdentity = new Map<string, number>(), byGUID = new Map<string, number>();
  const bySeal = new Map<string, number>();
  for (const rawReceipt of proof.same_row_receipts) {
    const entry = object(rawReceipt);
    if (!entry || (entry.direction !== "out" && entry.direction !== "in") ||
        !uuid(entry.logical_id) || entry.logical_id !== entry.logical_id.toLowerCase() ||
        typeof entry.canonical_guid !== "string" || !GUID.test(entry.canonical_guid) ||
        typeof entry.receipt !== "string" || !SEAL.test(entry.receipt)) return null;
    if (placeholder(entry.canonical_guid)) continue;
    const identity = key(entry.logical_id, entry.direction === "out" ? "message_id" : "reply_id");
    increment(byIdentity, identity);
    increment(byGUID, entry.canonical_guid);
    increment(bySeal, entry.receipt);
    entries.push({ identity, guid: entry.canonical_guid, seal: entry.receipt });
  }
  return new Map(entries.filter(e => byIdentity.get(e.identity) === 1 &&
    byGUID.get(e.guid) === 1 && bySeal.get(e.seal) === 1).map(e => [e.identity, e.guid]));
}

function rowMatches(row: ThreadItem | undefined, binding: VerifiedRowBinding): boolean {
  if (!row || row.origin !== "mairon" || row.retracted || placeholder(row.guid)) return false;
  const turn = row.turn;
  if (!turn || turn.state === "uncertain") return false;
  return binding.kind === "message_id"
    ? row.from_me && turn.id === binding.turnId && !turn.answers && binding.id === binding.turnId
    : !row.from_me && turn.state === "replied" && turn.id === null &&
      turn.answers === binding.turnId && binding.id === binding.turnId + ":reply";
}

// No reused projection/cache: the caller supplies the current newest request and
// the exact rows it intends to render. Any different request, rebind or reset is flat.
export function projectSyncedReplies(view: ReplyView): Projection {
  const replyTargets = new Map<string, ReplyTarget>();
  const childrenByParent = new Map<string, ThreadItem[]>();
  const flat = { topLevel: view.rows, childrenByParent: new Map<string, ThreadItem[]>(), replyTargets: new Map<string, ReplyTarget>() };
  const raw = object(view.rawPage);
  const scope = view.scope;
  if (!scope || view.threadedReplies !== true || view.receipt.mode !== "newest" ||
      view.receipt.transcriptContract !== PROOF_CONTRACT || !view.newestRequest ||
      view.receipt.request !== view.newestRequest || !sameScope(scope, view.receipt.scope) ||
      !raw || raw.stale !== false || raw.reset !== false || raw.epoch !== scope.epoch) return flat;
  const snapshot = object(raw.app_reply_links);
  if (!snapshot || snapshot.revision !== scope.revision || !Array.isArray(snapshot.edges) ||
      snapshot.edges.length > 50) return flat;
  const attested = attestedRows(raw, scope);
  if (!attested) return flat;
  let page;
  try { page = parseThreadPage(raw); } catch { return flat; }
  const pageRows = new Map(page.items.map(row => [row.guid, row]));
  const visible = new Map<string, ThreadItem | undefined>();
  for (const row of view.rows) visible.set(row.guid, visible.has(row.guid) ? undefined : row);
  const withdrawn = new Set(view.withdrawnGUIDs);
  const byGUID = new Map<string, number>(), byTarget = new Map<string, number>();
  const proofs = view.bindings.filter(b => sameScope(scope, b.scope) && b.request === view.newestRequest &&
    uuid(b.turnId) && replyKind(b.kind));
  for (const b of proofs) {
    const id = key(b.turnId, b.kind);
    increment(byGUID, b.guid);
    increment(byTarget, id);
  }
  const verified = new Map<string, VerifiedRowBinding>();
  for (const b of proofs) {
    const id = key(b.turnId, b.kind);
    if (byGUID.get(b.guid) !== 1 || byTarget.get(id) !== 1 || attested.get(id) !== b.guid ||
        withdrawn.has(b.guid) ||
        !rowMatches(visible.get(b.guid), b) || !rowMatches(pageRows.get(b.guid), b)) continue;
    verified.set(id, b);
    replyTargets.set(b.guid, { lane: "instinct", kind: b.kind, id: b.id });
  }
  const edges = snapshot.edges.map(object);
  const occurrences = new Map<string, number>();
  for (const e of edges) if (uuid(e?.child_id)) {
    occurrences.set(e.child_id, (occurrences.get(e.child_id) ?? 0) + 1);
  }
  const links = new Map<string, { child: VerifiedRowBinding; parent: VerifiedRowBinding }>();
  for (const e of edges) {
    if (!e || !uuid(e.child_id) || !uuid(e.parent_id) || !replyKind(e.parent_kind) ||
        e.child_id === e.parent_id || occurrences.get(e.child_id) !== 1) continue;
    const child = verified.get(key(e.child_id, "message_id"));
    const parent = verified.get(key(e.parent_id, e.parent_kind));
    if (child && parent) links.set(e.child_id, { child, parent });
  }

  const parentByChildGUID = new Map<string, string>();
  for (const [id, link] of links) {
    const visited = new Set<string>();
    let next: string = id;
    while (links.has(next) && !visited.has(next)) {
      visited.add(next);
      next = links.get(next)!.parent.turnId;
    }
    if (!visited.has(next)) parentByChildGUID.set(link.child.guid, link.parent.guid);
  }
  for (const row of view.rows) {
    const parent = parentByChildGUID.get(row.guid);
    if (!parent) continue;
    const children = childrenByParent.get(parent);
    if (children) children.push(row);
    else childrenByParent.set(parent, [row]);
  }
  return { childrenByParent, replyTargets, topLevel: view.rows.filter(row => !parentByChildGUID.has(row.guid)) };
}
