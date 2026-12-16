export type Reply = {
  route: string;
  guid?: string;
  turn?: string;
  historical?: boolean;
  read?: boolean;
  retracted?: boolean;
};
export type Decision = {
  workflow: string;
  repository: string;
  number: number;
  head: string;
  actionable: boolean;
};
type Seen = { unread: boolean; retracted: boolean };
type State = {
  scope: string;
  seededReplies: boolean;
  seededDecisions: boolean;
  replies: Record<string, Seen>;
  aliases: Record<string, string>;
  decisions: string[];
  seenDecisions: string[];
};

const key = (...parts: string[]) => JSON.stringify(parts);
const empty = (scope = ''): State => ({
  scope, seededReplies: false, seededDecisions: false, replies: {}, aliases: {}, decisions: [], seenDecisions: [],
});

/** Only normalized, verified incoming replies and authoritative card snapshots belong here. */
export class Attention {
  state: State;

  constructor(state = empty()) { this.state = state; }

  retainRoutes(scope: string, routes: readonly string[]): void {
    const allowed = new Set(routes);
    const routeOf = (key: string): string | null => {
      try {
        const parts: unknown = JSON.parse(key);
        return Array.isArray(parts) && typeof parts[0] === "string" ? parts[0] : null;
      } catch { return null; }
    };
    this.state.scope = scope;
    this.state.replies = Object.fromEntries(Object.entries(this.state.replies)
      .filter(([key]) => allowed.has(routeOf(key) ?? "")));
    this.state.aliases = Object.fromEntries(Object.entries(this.state.aliases)
      .filter(([key, target]) => allowed.has(routeOf(key) ?? "") && allowed.has(routeOf(target) ?? "")));
  }

  apply(input: { scope: string; stale?: boolean; replies?: Reply[]; decisionsSnapshot?: Decision[] }) {
    // A stale snapshot cannot establish a new active scope.
    if (!input.stale && input.scope !== this.state.scope) this.state = empty(input.scope);
    const state = this.state;
    const newReplies = new Set<string>();
    let newDecisions = 0;
    if (!input.stale) {
      for (const reply of input.replies ?? []) {
        const turn = reply.turn ? key(reply.route, 'turn', reply.turn) : undefined;
        const guid = reply.guid ? key(reply.route, 'guid', reply.guid) : undefined;
        const id = guid ?? (turn && (state.aliases[turn] ?? turn));
        if (!id) continue;
        let row = state.replies[id];
        if (guid && turn) {
          const previousID = state.aliases[turn] ?? turn;
          if (previousID !== guid && !state.aliases[turn]) {
            const previous = state.replies[previousID];
            if (previous) row = row ? {
              unread: row.unread && previous.unread,
              retracted: row.retracted || previous.retracted,
            } : previous;
            delete state.replies[previousID];
            if (newReplies.delete(previousID)) newReplies.add(guid);
          }
          state.aliases[turn] ??= guid;
        }
        if (!row) {
          row = { unread: state.seededReplies && !reply.historical, retracted: false };
          if (row.unread) newReplies.add(id);
        }
        if (reply.retracted) row.retracted = true;
        if (reply.read || row.retracted) row.unread = false;
        if (!row.unread) newReplies.delete(id);
        state.replies[id] = row;
      }
      if (input.replies !== undefined) state.seededReplies = true;
      if (input.decisionsSnapshot) {
        state.decisions = [...new Set(input.decisionsSnapshot.filter(d => d.actionable)
          .map(d => key(d.workflow, d.repository, String(d.number), d.head)))];
        const seen = new Set(state.seenDecisions);
        for (const id of state.decisions) if (!seen.has(id)) {
          if (state.seededDecisions) newDecisions++;
          seen.add(id);
        }
        state.seenDecisions = [...seen];
        state.seededDecisions = true;
      }
    }
    return { unread: Object.values(state.replies).filter(r => r.unread).length,
      decisions: state.decisions.length, alerts: newReplies.size + newDecisions };
  }
}
