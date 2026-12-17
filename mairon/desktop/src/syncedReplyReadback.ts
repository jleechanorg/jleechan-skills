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
  rawPage: unknown;
  rows: View["rows"];
  withdrawnGUIDs: View["withdrawnGUIDs"];
  transportReceipt: NegotiatedReadback | null;
}>;

const scopeKeys = ["lane", "account", "conversation", "epoch", "revision", "pairingGeneration", "provenanceBinding"] as const;
const CONTRACT = "scope-receipts-v1";
const HEX = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const GUID = /^[A-Za-z0-9][A-Za-z0-9:._-]{0,255}$/;
function record(x: unknown): Record<string, unknown> | undefined {
  return x !== null && typeof x === "object" && !Array.isArray(x) ? x as Record<string, unknown> : undefined;
}

// Only a successful authenticated transport may supply transportReceipt. The
// JSON body, cached transcript, cursor or a turn ID cannot negotiate a receipt.
// This projection does not persist capabilities or bindings across requests.
export function projectReadback(input: Inputs): ReturnType<typeof projectSyncedReplies> {
  const flat = { topLevel: input.rows, childrenByParent: new Map(), replyTargets: new Map() };
  const { currentScope: scope, transportReceipt: receipt } = input;
  const page = record(input.rawPage);
  if (!scope || scope.lane !== "instinct" || !receipt || receipt.mode !== "newest" ||
      receipt.transcriptContract !== CONTRACT || !input.threadedReplies || !input.newestRequest ||
      receipt.request !== input.newestRequest || !HEX.test(scope.provenanceBinding) ||
      scopeKeys.some(key => !scope[key] || scope[key] !== receipt.scope[key]) ||
      !page || page.stale !== false || page.reset !== false || page.epoch !== scope.epoch) return flat;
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
    rawPage: input.rawPage, rows: input.rows, bindings, withdrawnGUIDs: input.withdrawnGUIDs });
}
