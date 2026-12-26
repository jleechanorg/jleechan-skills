export type AppSide = "message_id" | "reply_id";
export type AppEntry = {
  id: string;
  accepted_at: number;
  parent_id: string | null;
  parent_kind: AppSide | null;
  state: "accepted" | "removed";
  text?: string;
  answer?: string | null;
};
export type HistoryRow = {entry: AppEntry; depth: number; unavailableParent: boolean};
export class AppHistoryChanged extends Error {}
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const entryOrder = (a: AppEntry, b: AppEntry) => a.accepted_at - b.accepted_at || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

function parseEntry(raw: unknown): AppEntry {
  if (!raw || typeof raw !== "object") throw new Error("Invalid saved conversation");
  const row = raw as AppEntry;
  if (!uuid.test(row.id) || !Number.isFinite(row.accepted_at) ||
      !(row.parent_id === null ? row.parent_kind === null : uuid.test(row.parent_id) &&
          (row.parent_kind === "message_id" || row.parent_kind === "reply_id"))) throw new Error("Invalid saved reply");
  const entry = {id: row.id, accepted_at: row.accepted_at, parent_id: row.parent_id, parent_kind: row.parent_kind};
  if (row.state === "removed") return {...entry, state: "removed"};
  if (row.state !== "accepted" || typeof row.text !== "string" || !(row.answer === null || typeof row.answer === "string")) {
    throw new Error("Invalid saved conversation");
  }
  return {...entry, state: "accepted", text: row.text, answer: row.answer};
}

export async function collectAppHistory(revision: string, fetchPage: (cursor?: string) => Promise<unknown>,
                                        current: () => boolean): Promise<AppEntry[]> {
  const entries: AppEntry[] = [], seen = new Set<string>(), cursors = new Set<string>();
  let cursor: string | undefined, snapshot: string | undefined;
  do {
    if (!current()) throw new AppHistoryChanged();
    const raw = await fetchPage(cursor);
    if (!current()) throw new AppHistoryChanged();
    if (!raw || typeof raw !== "object") throw new Error("Invalid saved conversation");
    const body = raw as {revision?: unknown; snapshot?: unknown; entries?: unknown; next?: unknown};
    if (body.revision !== revision || (snapshot !== undefined && snapshot !== body.snapshot)) throw new AppHistoryChanged();
    if (typeof body.snapshot !== "string" || !body.snapshot || !Array.isArray(body.entries) ||
        !(body.next === null || typeof body.next === "string" && body.next.length > 0 && body.next.length <= 256)) {
      throw new Error("Invalid saved conversation");
    }
    snapshot = body.snapshot;
    for (const rawEntry of body.entries) {
      const entry = parseEntry(rawEntry);
      if (seen.has(entry.id)) throw new Error("Duplicate saved message");
      seen.add(entry.id); entries.push(entry);
    }
    cursor = body.next ?? undefined;
    if (cursor) {
      if (cursors.has(cursor) || !body.entries.length) throw new Error("Invalid saved conversation cursor");
      cursors.add(cursor);
    }
  } while (cursor);
  return entries;
}

export function appRows(entries: AppEntry[]): HistoryRow[] {
  const sorted = [...entries].sort(entryOrder), byID = new Map(sorted.map((row) => [row.id, row]));
  const children = new Map<string, AppEntry[]>(), visited = new Set<string>(), result: HistoryRow[] = [];
  for (const row of sorted) if (row.parent_id && row.parent_id !== row.id && byID.has(row.parent_id)) {
    const group = children.get(row.parent_id) ?? [];
    group.push(row); children.set(row.parent_id, group);
  }
  function visit(root: AppEntry, unrelated: boolean) {
    const stack = [{entry: root, depth: 0, unavailableParent: unrelated}];
    while (stack.length) {
      const next = stack.pop()!;
      if (visited.has(next.entry.id)) continue;
      visited.add(next.entry.id); result.push(next);
      const descendants = children.get(next.entry.id) ?? [];
      for (let i = descendants.length - 1; i >= 0; i--) {
        stack.push({entry: descendants[i], depth: Math.min(3, next.depth + 1), unavailableParent: false});
      }
    }
  }
  for (const row of sorted) if (!row.parent_id || !byID.has(row.parent_id)) visit(row, row.parent_id !== null);
  for (const row of sorted) if (!visited.has(row.id)) visit(row, true); // Corrupt cycle: retain text without guessing a root link.
  return result;
}

/** Which saved snapshot a view shows. Only a complete read that started after the one on screen
 * replaces it, as a unit; a failed, partial, older or duplicate read changes nothing. */
export class SnapshotReads {
  private started = 0;
  private shown = 0;
  begin(): number { return ++this.started; }
  accept(read: number): boolean {
    if (read <= this.shown || read > this.started) return false;
    this.shown = read; return true;
  }
}
