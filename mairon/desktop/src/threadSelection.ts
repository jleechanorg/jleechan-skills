import type { ChatTurn, ReplyQuote, ThreadItem } from "./chatState.ts";

// An isolated view of one reply thread, built only from rows already loaded
// in the chat. It never fetches, and it never decides where a reply goes.
export type ThreadSelection = {
  // The tapped row: the reply whose quote was pressed (or any row in the thread).
  requested: string;
  // First row shown: the original, or the earliest loaded ancestor.
  root: ThreadItem | null;
  replies: ThreadItem[];
  status: "complete" | "partial" | "missing";
};

function byTime(a: ThreadItem, b: ThreadItem): number {
  return a.ts - b.ts || (a.guid < b.guid ? -1 : a.guid > b.guid ? 1 : 0);
}

export function selectThread(items: ThreadItem[], requested: string): ThreadSelection {
  const byGuid = new Map(items.map((item) => [item.guid, item]));
  const start = byGuid.get(requested);
  if (!start) return { requested, root: null, replies: [], status: "missing" };
  // Walk up to the top-most loaded ancestor, guarding against a cycle.
  let root = start;
  let missingParent: string | null = null;
  const seen = new Set([root.guid]);
  while (root.reply_to) {
    const parent = byGuid.get(root.reply_to.guid);
    if (!parent) {
      missingParent = root.reply_to.guid;
      break;
    }
    if (seen.has(parent.guid)) break;
    seen.add(parent.guid);
    root = parent;
  }
  // Every loaded row whose reply chain reaches the root, at any depth.
  const memo = new Map<string, boolean>([[missingParent ?? root.guid, true]]);
  const reaches = (item: ThreadItem, path: Set<string>): boolean => {
    const known = memo.get(item.guid);
    if (known !== undefined) return known;
    const parentGuid = item.reply_to?.guid;
    const parent = parentGuid ? byGuid.get(parentGuid) : undefined;
    const result = (missingParent !== null && parentGuid === missingParent) ||
      (!!parent && !path.has(parent.guid) && reaches(parent, new Set([...path, item.guid])));
    memo.set(item.guid, result);
    return result;
  };
  if (missingParent !== null) {
    // Use the earliest loaded direct child as the partial anchor, regardless
    // of which sibling was pressed. Never use the missing GUID as a send target.
    const anchor = items.filter(item => item.reply_to?.guid === missingParent).sort(byTime)[0];
    if (anchor) root = anchor;
  }
  const replies = items
    .filter((item) => item.guid !== root.guid && item.reply_to && reaches(item, new Set()))
    .sort(byTime);
  return { requested, root, replies, status: missingParent !== null ? "partial" : "complete" };
}

export function replyCountLabel(count: number): string {
  return count === 1 ? "1 reply" : count + " replies";
}

export function threadReplyCountLabel(selection: ThreadSelection): string {
  if (selection.status !== "partial") return replyCountLabel(selection.replies.length);
  // The row displayed in the root position is itself a reply when the original is missing.
  const count = selection.replies.length + (selection.root ? 1 : 0);
  return count === 1 ? "1 loaded reply" : count + " loaded replies";
}

export function threadNotice(selection: ThreadSelection): string {
  if (selection.status === "missing") return "This message isn't loaded here. Nothing to show.";
  if (selection.status === "partial")
    return "The start of this thread isn't loaded here. Load earlier messages in the chat to see it.";
  return "";
}

export const NO_TARGET =
  "Replies to this thread can't be sent from here. Nothing will be sent.";

// The only reply target a thread may use: the existing flat-transport target of
// its original, i.e. a local turn's message_id (or, for an answer row, its
// reply_id) on this lane, sent at the lane's current revision. Anything else,
// including a thread whose original isn't loaded, has no target.
export function threadReplyTarget(
  selection: ThreadSelection | null,
  lane: { id: string; revision?: string; threaded_replies?: boolean } | undefined,
  turns: ChatTurn[],
): ReplyQuote | null {
  const root = selection?.status === "complete" ? selection.root : null;
  if (!root || root.reply_to || root.retracted || !root.turn) return null;
  if (!lane || lane.threaded_replies !== true || !lane.revision) return null;
  const answered = root.turn.answers ?? null;
  const localId = answered ?? root.turn.id;
  if (!localId) return null;
  // Restored turns can contain duplicate IDs. Treat a second current mapping
  // as ambiguous even if one copy is malformed or happens to agree today.
  const matches = turns.filter((turn) => turn.id === localId
    && turn.lane === lane.id && turn.revision === lane.revision);
  if (matches.length !== 1) return null;
  const local = matches[0]!;
  const id = answered ? local.replyId : local.messageId;
  const quoted = (answered ? local.reply : local.text)?.trim();
  if (!id || !quoted) return null;
  return {
    lane: lane.id,
    kind: answered ? "reply_id" : "message_id",
    id,
    text: quoted.slice(0, 700),
    revision: lane.revision,
  };
}


// A freshly accepted destination response governs send admission immediately;
// React's visual update can be deferred after the network continuation.
export function publishThreadLanes<T>(
  guard: { current: { lanes: T[]; supported: boolean } },
  lanes: T[],
  render: (lanes: T[]) => void,
): void {
  guard.current = { ...guard.current, lanes };
  render(lanes);
}
