import type { ThreadItem } from "./chatState.ts";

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
  let partial = false;
  const seen = new Set([root.guid]);
  while (root.reply_to) {
    const parent = byGuid.get(root.reply_to.guid);
    if (!parent) {
      partial = true;
      break;
    }
    if (seen.has(parent.guid)) break;
    seen.add(parent.guid);
    root = parent;
  }
  // Every loaded row whose reply chain reaches the root, at any depth.
  const memo = new Map<string, boolean>([[root.guid, true]]);
  const reaches = (item: ThreadItem, path: Set<string>): boolean => {
    const known = memo.get(item.guid);
    if (known !== undefined) return known;
    const parent = item.reply_to ? byGuid.get(item.reply_to.guid) : undefined;
    const result = !!parent && !path.has(parent.guid) &&
      reaches(parent, new Set([...path, item.guid]));
    memo.set(item.guid, result);
    return result;
  };
  const replies = items
    .filter((item) => item.guid !== root.guid && item.reply_to && reaches(item, new Set()))
    .sort(byTime);
  return { requested, root, replies, status: partial ? "partial" : "complete" };
}

export function replyCountLabel(count: number): string {
  return count === 1 ? "1 reply" : count + " replies";
}

export function threadNotice(selection: ThreadSelection): string {
  if (selection.status === "missing") return "This message isn't loaded here. Nothing to show.";
  if (selection.status === "partial")
    return "The start of this thread isn't loaded here. Load earlier messages in the chat to see it.";
  return "";
}

export const NO_TARGET =
  "Replies to this thread can't be sent from here. Nothing will be sent.";
