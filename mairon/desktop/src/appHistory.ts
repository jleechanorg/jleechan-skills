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
export type AppHistorySnapshot = {revision: string; snapshot: string; entries: AppEntry[]};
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
                                        current: () => boolean,
                                        previous?: AppHistorySnapshot | null): Promise<AppHistorySnapshot> {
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
    const pageEntries = body.entries.map(parseEntry);
    for (const entry of pageEntries) {
      if (seen.has(entry.id)) throw new Error("Duplicate saved message");
      seen.add(entry.id);
    }
    if (cursor === undefined && previous?.revision === revision && previous.snapshot === body.snapshot) {
      if (body.next !== null && !pageEntries.length) throw new Error("Invalid saved conversation cursor");
      return previous;
    }
    snapshot = body.snapshot;
    entries.push(...pageEntries);
    cursor = body.next ?? undefined;
    if (cursor) {
      if (cursors.has(cursor) || !body.entries.length) throw new Error("Invalid saved conversation cursor");
      cursors.add(cursor);
    }
  } while (cursor);
  return {revision, snapshot: snapshot!, entries};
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

export const STALE_COPY = "Couldn't refresh. Showing the last saved copy.";

/** What one finished read means for the screen. */
export type ReadOutcome =
  | {kind: "show"; entries: AppEntry[]; stale: boolean} // Show this complete snapshot; stale if a newer read failed.
  | {kind: "stale"}                                      // Keep what is on screen and say it may be out of date.
  | {kind: "offline"}                                    // Nothing on screen and no read left to wait for.
  | {kind: "none"};                                      // Change nothing.

/** Saved-history reads for one scope (the Instinct lane at one destination revision). The newest
 * complete read wins, the same rule as iOS's SavedHistoryView: reads in the same scope run side by
 * side and a newer one never cancels an older one, so a failed newer read can't throw away an older
 * read that completes. An older complete read never replaces a newer one on screen, and when a read
 * lands every older one still open is let go. At most `maxOpen` reads are open: starting another one
 * stops the newest open read and keeps the oldest, so something always gets to finish. A new scope
 * (another revision) stops every read and clears the screen, so another destination's rows never
 * show; `invalidate` does the same for a pairing or route change, and keeps the screen for a send. */
export class SavedReads {
  static readonly maxOpen = 2;
  private scope: string | null = null;
  private started = 0;
  private shown = 0;
  private floor = 0;
  private failed = 0;
  private open = new Map<number, AbortController>();
  private snapshot: AppHistorySnapshot | null = null;
  private snapshotScope: string | null = null;
  /** True while a complete snapshot of the current scope is on screen. */
  onScreen = false;

  begin(scope: string): {read: number; signal: AbortSignal; fresh: boolean} {
    const fresh = scope !== this.scope;
    if (fresh) { this.invalidate(true); this.scope = scope; }
    if (this.open.size >= SavedReads.maxOpen) this.drop(Math.max(...this.open.keys()));
    const read = ++this.started, controller = new AbortController();
    this.open.set(read, controller);
    return {read, signal: controller.signal, fresh};
  }

  /** The read is still open: not landed, failed, stopped or invalidated. */
  live(read: number): boolean { return this.open.has(read); }

  previous(scope: string, revision: string): AppHistorySnapshot | null {
    return this.scope === scope && this.snapshotScope === scope && this.snapshot?.revision === revision
      ? this.snapshot : null;
  }

  /** Stops one open read; it can no longer land. */
  drop(read: number): void { this.open.get(read)?.abort(); this.open.delete(read); }

  complete(read: number, snapshot: AppHistorySnapshot): ReadOutcome {
    if (!this.open.has(read)) return {kind: "none"};
    this.open.delete(read);
    if (read <= this.floor || read <= this.shown) return {kind: "none"};
    this.snapshot = snapshot;
    this.snapshotScope = this.scope;
    this.shown = read; this.onScreen = true;
    for (const other of [...this.open.keys()]) if (other < read) this.drop(other);
    return {kind: "show", entries: snapshot.entries, stale: this.failed > read};
  }

  fail(read: number): ReadOutcome {
    if (!this.open.has(read)) return {kind: "none"};
    this.open.delete(read);
    if (read <= this.floor || read <= this.shown) return {kind: "none"};
    this.failed = Math.max(this.failed, read);
    // Another open read may still land; it decides what shows.
    if ([...this.open.keys()].some(other => other > this.shown)) return {kind: "none"};
    return this.onScreen ? {kind: "stale"} : {kind: "offline"};
  }

  /** Stops every open read so none can land. `cleared` says the screen was emptied (unpairing,
   * route change, deactivation, going offline, removal); a send keeps it. */
  invalidate(cleared: boolean): void {
    for (const read of [...this.open.keys()]) this.drop(read);
    this.floor = this.started;
    if (cleared) { this.onScreen = false; this.snapshot = null; this.snapshotScope = null; }
  }
}

/** One read of the saved conversation, as AppConversation runs it: up to one retry when the
 * snapshot changes under it, then its outcome. `onFresh` runs at once when this read starts a new
 * scope, so the caller clears the screen before anything else lands. */
export async function savedRefresh(reads: SavedReads, scope: string, revision: string,
                                   fetchPage: (cursor: string | undefined, signal: AbortSignal) => Promise<unknown>,
                                   current: () => boolean, onFresh: () => void = () => {}): Promise<ReadOutcome> {
  const {read, signal, fresh} = reads.begin(scope);
  if (fresh) onFresh();
  const live = () => current() && reads.live(read) && !signal.aborted;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const snapshot = await collectAppHistory(revision, (cursor) => fetchPage(cursor, signal), live,
        reads.previous(scope, revision));
      if (!current()) { reads.drop(read); return {kind: "none"}; }
      return reads.complete(read, snapshot);
    } catch (error) {
      if (!live()) { reads.drop(read); return {kind: "none"}; }
      if (attempt === 0 && ((error as {status?: number}).status === 409 || error instanceof AppHistoryChanged)) continue;
      return reads.fail(read);
    }
  }
  return {kind: "none"};
}

export type SavedSetters = {
  entries: (entries: AppEntry[]) => void;
  phase: (phase: "ready" | "offline") => void;
  notice: (update: (current: string) => string) => void;
};

/** Puts one read's outcome on screen. Drafts and reply targets are not touched here. */
export function applySavedOutcome(outcome: ReadOutcome, set: SavedSetters): void {
  if (outcome.kind === "show") {
    set.entries(outcome.entries); set.phase("ready");
    set.notice(text => outcome.stale ? STALE_COPY : text === STALE_COPY ? "" : text);
  } else if (outcome.kind === "stale") set.notice(() => STALE_COPY);
  else if (outcome.kind === "offline") set.phase("offline");
}
