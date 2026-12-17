import { projectSyncedReplies } from "./syncedReplyProjection.ts";

type View = Parameters<typeof projectSyncedReplies>[0];
type Scope = NonNullable<View["scope"]>;
export type NegotiatedReadback = Readonly<{
  scope: Scope;
  request: string;
  mode: View["receipt"]["mode"];
  transcriptContract: string;
}>;
type Inputs = Readonly<{
  currentScope: Scope | null;
  newestRequest: string;
  threadedReplies: boolean;
  verifiedPage: VerifiedReplyPage | null;
  rows: View["rows"];
  withdrawnGUIDs: View["withdrawnGUIDs"];
}>;

const scopeKeys = ["lane", "account", "conversation", "epoch", "revision", "pairingGeneration", "provenanceBinding"] as const;
const CONTRACT = "scope-receipts-v1";
const HEX = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const GUID = /^[A-Za-z0-9][A-Za-z0-9:._-]{0,255}$/;
function record(x: unknown): Record<string, unknown> | undefined {
  return x !== null && typeof x === "object" && !Array.isArray(x) ? x as Record<string, unknown> : undefined;
}

const pageProof: unique symbol = Symbol("verified reply page");
export type VerifiedReplyPage = Readonly<{ [pageProof]: true }>;
type AuthenticatedReply = Readonly<{ body: string; receipt: NegotiatedReadback }>;
type ReadAndVerify = (expected: NegotiatedReadback) => Promise<AuthenticatedReply | null>;
const verified = new WeakMap<VerifiedReplyPage, { page: Record<string, unknown>; receipt: NegotiatedReadback }>();

function sameReceipt(a: NegotiatedReadback, b: NegotiatedReadback): boolean {
  return a.mode === "newest" && b.mode === a.mode && !!a.request && b.request === a.request &&
    a.transcriptContract === CONTRACT && b.transcriptContract === CONTRACT && a.scope.lane === "instinct" &&
    HEX.test(a.scope.provenanceBinding) && scopeKeys.every(key => !!a.scope[key] && a.scope[key] === b.scope[key]);
}

// The registered transport verifier must authenticate the body and receipt
// together from this exact request. It must not derive a receipt from body JSON,
// cached pages, a cursor, or a turn ID. The returned token retains only the
// parsed bytes from that invocation; an independent caller cannot pair it with
// another body or construct one by copying fields out of a response.
export async function readVerifiedReplyPage(expected: NegotiatedReadback, readAndVerify: ReadAndVerify): Promise<VerifiedReplyPage | null> {
  try {
    const request = Object.freeze({ ...expected, scope: Object.freeze({ ...expected.scope }) });
    if (!sameReceipt(request, request)) return null;
    const response = await readAndVerify(request);
    if (!response || typeof response.body !== "string" || !sameReceipt(request, response.receipt)) return null;
    const page = record(JSON.parse(response.body));
    if (!page) return null;
    const token: VerifiedReplyPage = Object.freeze({ [pageProof]: true as const });
    verified.set(token, { page, receipt: request });
    return token;
  } catch {
    return null;
  }
}

// The renderer can pass display rows, but cannot substitute an unverified body.
export function projectReadback(input: Inputs): ReturnType<typeof projectSyncedReplies> {
  const flat = { topLevel: input.rows, childrenByParent: new Map(), replyTargets: new Map() };
  const scope = input.currentScope;
  const readback = input.verifiedPage && verified.get(input.verifiedPage);
  if (!scope || !input.threadedReplies || !readback) return flat;
  const { page, receipt } = readback;
  if (!sameReceipt({ ...receipt, scope, request: input.newestRequest }, receipt) ||
      page.stale !== false || page.reset !== false || page.epoch !== scope.epoch) return flat;
  const proof = record(page.transcript_proof);
  const bound = record(proof?.scope);
  const links = record(page.app_reply_links);
  if (!proof || proof.contract !== CONTRACT || !bound || bound.binding !== scope.provenanceBinding ||
      bound.epoch !== scope.epoch || bound.destination !== scope.lane ||
      !Array.isArray(proof.same_row_receipts) || proof.same_row_receipts.length > 2048 ||
      !links || links.revision !== scope.revision || !Array.isArray(links.edges) || links.edges.length > 50) return flat;

  const bindings: View["bindings"][number][] = [];
  for (const value of proof.same_row_receipts) {
    const row = record(value);
    if (!row || typeof row.logical_id !== "string" || !UUID.test(row.logical_id) ||
        typeof row.canonical_guid !== "string" || !GUID.test(row.canonical_guid) ||
        typeof row.receipt !== "string" || !HEX.test(row.receipt) ||
        (row.direction !== "in" && row.direction !== "out")) return flat;
    const incoming = row.direction === "in";
    bindings.push({ guid: row.canonical_guid, turnId: row.logical_id, kind: incoming ? "reply_id" : "message_id",
      id: incoming ? row.logical_id + ":reply" : row.logical_id, scope, request: receipt.request });
  }
  return projectSyncedReplies({ scope, receipt, threadedReplies: input.threadedReplies, newestRequest: input.newestRequest,
    rawPage: page, rows: input.rows, bindings, withdrawnGUIDs: input.withdrawnGUIDs });
}
