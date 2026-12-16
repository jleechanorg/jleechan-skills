export type TurnState =
  | "queued"
  | "sending"
  | "not_sent"
  | "uncertain"
  | "pending"
  | "replied";

export type ChatMedia = {
  id: string;
  kind: "image" | "video" | "file";
  label?: string | null;
  name?: string;
  mime?: string;
  size?: number;
};

export type ChatTurn = {
  id: string;
  lane: string;
  text: string;
  reply?: string | null;
  state: TurnState;
  media?: ChatMedia[];
  createdAt: number;
  error?: string;
  attachmentName?: string;
  attachmentNames?: string[];
  replyTo?: ChatReplyTarget;
  replyRevision?: string;
  replyText?: string;
  messageId?: string;
  replyId?: string;
  revision?: string;
};

export type ChatReplyTarget = {
  lane: string;
  kind: "reply_id" | "message_id";
  id: string;
};

export type ReplyQuote = ChatReplyTarget & {
  text: string;
  revision?: string;
};

export type LaneDraft = {
  text: string;
  replyTo?: ReplyQuote | null;
  sendingTurnId?: string;
};

const HISTORY_KEY = "mairon.desktop.chat.v1";
const COMPOSER_KEY = "mairon.desktop.composer.v1";
const THREAD_KEY = "mairon.desktop.thread.v1";
const THREAD_INVALIDATION_KEY = "mairon.desktop.thread.invalidated.v1";

export type ComposerState = {
  drafts: Record<string, LaneDraft>;
  quotes: Record<string, ReplyQuote | null>;
};

export function isVerifiedPairingChange(previousScope: string | null | undefined, nextScope: string | null | undefined): boolean {
  const verified = (scope: string | null | undefined) => Boolean(scope && !scope.startsWith("legacy-instinct:"));
  return verified(previousScope) && verified(nextScope) && previousScope !== nextScope;
}

export function clearComposerLane(value: ComposerState, lane: string): ComposerState {
  const drafts = { ...value.drafts };
  const quotes = { ...value.quotes };
  delete drafts[lane];
  delete quotes[lane];
  return { drafts, quotes };
}

export function turnMatchesRevision(turn: ChatTurn, revision: string | undefined): boolean {
  return turn.revision === revision;
}

export function turnsForRevision(turns: ChatTurn[], revision: string | undefined): ChatTurn[] {
  return revision ? turns.filter((turn) => turnMatchesRevision(turn, revision)) : turns;
}

export function loadComposer(turns: Record<string, ChatTurn[]>): ComposerState {
  try {
    const value: unknown = JSON.parse(
      localStorage.getItem(COMPOSER_KEY) ?? "{}",
    );
    if (!value || typeof value !== "object") return { drafts: {}, quotes: {} };
    const candidate = value as Partial<ComposerState>;
    const drafts = candidate.drafts && typeof candidate.drafts === "object"
      ? { ...candidate.drafts } : {};
    const quotes = candidate.quotes && typeof candidate.quotes === "object"
      ? { ...candidate.quotes } : {};
    for (const [lane, draft] of Object.entries(drafts)) {
      if (!draft?.sendingTurnId) continue;
      // A same-lane durable turn owns this exact draft even if clearing the
      // composer was interrupted. An unmatched marker never consumes a draft.
      if (Array.isArray(turns[lane]) && turns[lane].some(turn => turn.id === draft.sendingTurnId)) {
        delete drafts[lane];
        delete quotes[lane];
      }
    }
    return { drafts, quotes };
  } catch {
    return { drafts: {}, quotes: {} };
  }
}

export function saveComposer(value: ComposerState): boolean {
  try {
    localStorage.setItem(COMPOSER_KEY, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}
const STATES: Record<TurnState, number> = {
  queued: -1,
  sending: 0,
  not_sent: 1,
  uncertain: 2,
  pending: 3,
  replied: 4,
};

export function loadTurns(): Record<string, ChatTurn[]> {
  try {
    const value: unknown = JSON.parse(
      localStorage.getItem(HISTORY_KEY) ?? "{}",
    );
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    const result: Record<string, ChatTurn[]> = {};
    for (const [lane, turns] of Object.entries(value)) {
      if (!Array.isArray(turns)) continue;
      result[lane] = turns
        .filter((turn): turn is ChatTurn =>
          Boolean(
            turn &&
              typeof turn === "object" &&
              typeof turn.id === "string" &&
              turn.lane === lane &&
              typeof turn.text === "string" &&
              turn.state in STATES,
          ),
        )
        .map((turn) =>
          turn.state === "sending"
            ? { ...turn, state: "uncertain" as const }
            : turn,
        );
    }
    return result;
  } catch {
    return {};
  }
}

export function saveTurns(turns: Record<string, ChatTurn[]>): boolean {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(turns));
    return true;
  } catch {
    return false;
  }
}

// Only an explicit negative acknowledgment, a refusal before submission, or a
// validation rejection proves a turn was not sent; anything else is uncertain.
export function failedDeliveryState(
  submitted: boolean,
  failure: { notSent?: boolean; status?: number },
): "not_sent" | "uncertain" {
  return !submitted || failure.notSent === true || failure.status === 422 || failure.status === 400
    ? "not_sent"
    : "uncertain";
}

export function withoutTurn(
  turns: Record<string, ChatTurn[]>,
  lane: string,
  id: string,
): Record<string, ChatTurn[]> {
  return { ...turns, [lane]: (turns[lane] ?? []).filter((turn) => turn.id !== id) };
}

export function mergeTurn(
  previous: ChatTurn,
  next: Partial<ChatTurn>,
): ChatTurn {
  const merged = { ...previous, ...next, id: previous.id, lane: previous.lane };
  const priorRank = STATES[previous.state];
  const nextState = next.state ?? previous.state;
  if (STATES[nextState] < priorRank) merged.state = previous.state;
  if (previous.state === "replied") {
    merged.state = "replied";
    merged.reply = previous.reply;
    merged.media = previous.media;
  }
  return merged;
}

export type ThreadReaction = {
  type: string;
  emoji: string;
  from_me: boolean;
  ts: number;
};

export type ThreadAttachment = {
  id: string;
  kind: "image" | "video" | "file";
  name?: string;
  mime?: string;
  size?: number;
};

export type ThreadTurn = {
  // null on an answer row: the relay names the answered turn in `answers` instead.
  id: string | null;
  state: "pending" | "uncertain" | "replied";
  answers?: string | null;
};

export type ThreadItem = {
  guid: string;
  ts: number;
  from_me: boolean;
  text: string | null;
  reply_to: { guid: string; excerpt: string | null } | null;
  reactions: ThreadReaction[];
  attachments: ThreadAttachment[];
  edited: boolean;
  retracted: boolean;
  origin: "mairon" | "external";
  turn: ThreadTurn | null;
  truncated?: boolean;
};

export type ThreadPage = {
  items: ThreadItem[];
  next_after: string | null;
  prev_before: string | null;
  has_earlier: boolean;
  has_more: boolean;
  stale: boolean;
  reset: boolean;
  epoch: string;
  server_time: number;
};

export type ThreadMode = "newest" | "after" | "before";

export type ThreadState = {
  invalidated?: boolean;
  scope: string | null;
  epoch: string | null;
  items: Record<string, ThreadItem>;
  after: string | null;
  before: string | null;
  hasEarlier: boolean;
  syncedAt: number;
  retractedGUIDs?: string[];
};

const THREAD_PAGE_LIMIT = 200;
const THREAD_TEXT_LIMIT = 64 * 1024;
const THREAD_CACHE_LIMIT = 500;
const CURSOR_LIMIT = 256;
const UNSAFE = /[\u0000-\u001f\u007f]/;

export function emptyThread(): ThreadState {
  return { scope: null, epoch: null, items: {}, after: null, before: null, hasEarlier: false, syncedAt: 0 };
}

function fail(): never {
  throw new Error("Invalid thread page");
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) fail();
  return value as Record<string, unknown>;
}

function token(value: unknown, limit = 200): string {
  if (typeof value !== "string" || !value || value.length > limit || UNSAFE.test(value)) fail();
  return value;
}

function optionalText(value: unknown, limit: number): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string" || value.length > limit) fail();
  return value;
}

function parseItem(raw: unknown): ThreadItem {
  const value = record(raw);
  const guid = token(value.guid);
  if (typeof value.ts !== "number" || !Number.isFinite(value.ts) || value.ts <= 0) fail();
  if (typeof value.from_me !== "boolean") fail();
  if (value.origin !== "mairon" && value.origin !== "external") fail();
  const reactions = Array.isArray(value.reactions) ? value.reactions : [];
  const attachments = Array.isArray(value.attachments) ? value.attachments : [];
  let replyTo: ThreadItem["reply_to"] = null;
  if (value.reply_to) {
    const target = record(value.reply_to);
    replyTo = { guid: token(target.guid), excerpt: optionalText(target.excerpt, 400) };
  }
  let turn: ThreadTurn | null = null;
  if (value.turn) {
    const source = record(value.turn);
    if (!["pending", "uncertain", "replied"].includes(String(source.state))) fail();
    const answers = source.answers ? token(source.answers, 64) : null;
    turn = {
      id: answers && source.id === null ? null : token(source.id, 64),
      state: source.state as ThreadTurn["state"],
      answers,
    };
  }
  return {
    guid,
    ts: value.ts,
    from_me: value.from_me,
    text: optionalText(value.text, THREAD_TEXT_LIMIT),
    reply_to: replyTo,
    reactions: reactions.map((entry) => {
      const reaction = record(entry);
      if (typeof reaction.from_me !== "boolean") fail();
      return {
        type: token(reaction.type, 64),
        emoji: token(reaction.emoji, 32),
        from_me: reaction.from_me,
        ts: typeof reaction.ts === "number" ? reaction.ts : 0,
      };
    }),
    attachments: attachments.map((entry) => {
      const attachment = record(entry);
      if (!["image", "video", "file"].includes(String(attachment.kind))) fail();
      return {
        id: token(attachment.id, 256),
        kind: attachment.kind as ThreadAttachment["kind"],
        name: typeof attachment.name === "string" ? attachment.name : undefined,
        mime: typeof attachment.mime === "string" ? attachment.mime : undefined,
        size:
          typeof attachment.size === "number" && Number.isSafeInteger(attachment.size)
            ? attachment.size
            : undefined,
      };
    }),
    edited: value.edited === true,
    retracted: value.retracted === true,
    origin: value.origin,
    turn,
    ...(value.truncated === true ? { truncated: true } : {}),
  };
}

export function parseThreadPage(raw: unknown, mode: ThreadMode = "newest"): ThreadPage {
  const value = record(raw);
  if (!Array.isArray(value.items) || value.items.length > THREAD_PAGE_LIMIT) fail();
  const items = value.items.map(parseItem);
  if (new Set(items.map((entry) => entry.guid)).size !== items.length) fail();
  if (typeof value.has_earlier !== "boolean" || typeof value.has_more !== "boolean") fail();
  if ((value.stale !== undefined && typeof value.stale !== "boolean")
      || (value.reset !== undefined && typeof value.reset !== "boolean")) fail();
  const nextAfter = mode === "before" && value.next_after === null
    ? null
    : token(value.next_after, CURSOR_LIMIT);
  const prevBefore = value.prev_before === null ? null : token(value.prev_before, CURSOR_LIMIT);
  if (mode !== "before" && nextAfter === null) fail();
  if (value.has_earlier && prevBefore === null) fail();
  return {
    items,
    next_after: nextAfter,
    prev_before: prevBefore,
    has_earlier: value.has_earlier,
    has_more: value.has_more,
    stale: value.stale === true,
    reset: value.reset === true,
    epoch: token(value.epoch, CURSOR_LIMIT),
    server_time: typeof value.server_time === "number" ? value.server_time : 0,
  };
}

// A Mairon turn row and its placeholder share the turn id; an answer row keeps its own guid.
function itemKey(item: ThreadItem): string {
  return item.turn && !item.turn.answers ? "t:" + item.turn.id : "g:" + item.guid;
}

function retractionGUIDs(state: ThreadState): Set<string> {
  return new Set([
    ...(state.retractedGUIDs ?? []),
    ...Object.values(state.items).filter((item) => item.retracted).map((item) => item.guid),
  ]);
}

function redactRetiredQuotes(items: Record<string, ThreadItem>, retracted: Set<string>): Record<string, ThreadItem> {
  return Object.fromEntries(Object.entries(items).map(([key, item]) => {
    const quote = item.reply_to;
    return [key, quote && quote.excerpt !== null && retracted.has(quote.guid)
      ? { ...item, reply_to: { guid: quote.guid, excerpt: null } }
      : item];
  }));
}

export function mergeThread(
  state: ThreadState,
  page: ThreadPage,
  mode: ThreadMode,
  options: { replace?: boolean; stale?: boolean } = {},
): ThreadState {
  if (state.epoch !== null && state.epoch !== page.epoch) {
    // The chat changed under the cache. A partial page cannot rebuild it, so reload the newest page.
    return mode === "newest"
      ? mergeThread({ ...emptyThread(), epoch: page.epoch }, page, mode, options)
      : { ...emptyThread(), epoch: page.epoch };
  }
  const items = { ...(options.replace ? {} : state.items) };
  const retracted = retractionGUIDs(state);
  const loaded = mode === "before" ? new Set(Object.values(items).map((item) => item.guid)) : null;
  for (const incoming of page.items) if (incoming.retracted) retracted.add(incoming.guid);
  for (const incoming of page.items) {
    if (!incoming.retracted && (retracted.has(incoming.guid)
      || loaded?.has(incoming.guid))) continue;
    const key = itemKey(incoming);
    for (const [other, existing] of Object.entries(items))
      if (other !== key && existing.guid === incoming.guid) delete items[other];
    items[key] = incoming;
  }
  const next: ThreadState = {
    ...state, epoch: page.epoch,
    items: redactRetiredQuotes(items, retracted), retractedGUIDs: [...retracted],
    syncedAt: mode === "before" || options.stale ? state.syncedAt : page.server_time || Date.now(),
  };
  if (!options.stale) {
    if (mode === "after") next.after = page.next_after;
    if (mode === "before" || (mode === "newest" && (options.replace || state.before === null))) {
      next.before = page.prev_before;
      next.hasEarlier = page.has_earlier;
    }
    if (mode === "newest" && (options.replace || state.after === null)) next.after = page.next_after;
  }
  return next;
}

function byTime(a: ThreadItem, b: ThreadItem): number {
  return a.ts - b.ts || (a.guid < b.guid ? -1 : a.guid > b.guid ? 1 : 0);
}

export function threadList(state: ThreadState): ThreadItem[] {
  return Object.values(state.items).sort(byTime);
}

export function reactionChips(item: ThreadItem): { emoji: string; count: number; mine: boolean }[] {
  const chips = new Map<string, { emoji: string; count: number; mine: boolean }>();
  for (const reaction of item.reactions) {
    const chip = chips.get(reaction.emoji) ?? { emoji: reaction.emoji, count: 0, mine: false };
    chip.count += 1;
    chip.mine ||= reaction.from_me;
    chips.set(reaction.emoji, chip);
  }
  return [...chips.values()];
}

// Local turns the server thread has not taken over yet. Older sent turns are covered by earlier pages.
export function uncoveredTurns(turns: ChatTurn[], state: ThreadState): ChatTurn[] {
  const covered = new Set(
    Object.values(state.items).flatMap((entry) =>
      entry.turn && !entry.turn.answers ? [entry.turn.id] : [],
    ),
  );
  const oldest = threadList(state)[0]?.ts ?? 0;
  return turns.filter((turn) => {
    if (covered.has(turn.id)) return false;
    const sentState = turn.state === "pending" || turn.state === "uncertain" || turn.state === "replied";
    return !(sentState && state.hasEarlier && turn.createdAt < oldest);
  });
}

export function loadThread(): ThreadState {
  try {
    const invalidation = localStorage.getItem(THREAD_INVALIDATION_KEY) || sessionStorage.getItem(THREAD_INVALIDATION_KEY);
    if (invalidation) {
      let scope: string | null = null;
      let retractedGUIDs: string[] = [];
      try {
        const manifest = JSON.parse(invalidation);
        scope = typeof manifest.scope === "string" ? manifest.scope : null;
        retractedGUIDs = Array.isArray(manifest.retractedGUIDs)
          ? manifest.retractedGUIDs.map((guid: unknown) => token(guid, CURSOR_LIMIT))
          : [];
      } catch { /* legacy marker still invalidates all cached rows */ }
      return { ...emptyThread(), invalidated: true, scope, retractedGUIDs };
    }
    const stored = record(JSON.parse(localStorage.getItem(THREAD_KEY) ?? "null"));
    if (typeof stored.epoch !== "string") return emptyThread();
    const items = Object.values(record(stored.items)).map(parseItem);
    const cached = Object.fromEntries(items.map((entry) => [itemKey(entry), entry]));
    const prior = Array.isArray(stored.retractedGUIDs)
      ? stored.retractedGUIDs.map((guid: unknown) => token(guid, CURSOR_LIMIT)) : [];
    const retracted = retractionGUIDs({ ...emptyThread(), items: cached, retractedGUIDs: prior });
    return {
      scope: typeof stored.scope === "string" ? stored.scope : null,
      epoch: stored.epoch,
      items: redactRetiredQuotes(cached, retracted),
      retractedGUIDs: [...retracted],
      after: typeof stored.after === "string" ? stored.after : null,
      before: typeof stored.before === "string" ? stored.before : null,
      hasEarlier: stored.hasEarlier === true,
      syncedAt: typeof stored.syncedAt === "number" ? stored.syncedAt : 0,
    };
  } catch {
    return emptyThread();
  }
}

export function saveThread(state: ThreadState): boolean {
  try {
    const retracted = retractionGUIDs(state);
    const list = threadList({ ...state, items: redactRetiredQuotes(state.items, retracted) });
    const kept = list.slice(-THREAD_CACHE_LIMIT);
    // A capped cache lost its older cursor; refetch the newest page on restore instead.
    const capped = kept.length < list.length;
    localStorage.setItem(
      THREAD_KEY,
      JSON.stringify({
        ...state,
        retractedGUIDs: [...retracted],
        items: Object.fromEntries(kept.map((entry) => [itemKey(entry), entry])),
        after: capped ? null : state.after,
        before: capped ? null : state.before,
        hasEarlier: capped ? true : state.hasEarlier,
      }),
    );
    return true;
  } catch {
    // The thread is re-fetched from the relay if storage is full or disabled.
    return false;
  }
}

export function invalidateThreadCache(state: Pick<ThreadState, "scope" | "retractedGUIDs"> = { scope: null, retractedGUIDs: [] }): void {
  const marker = JSON.stringify({ scope: state.scope, retractedGUIDs: state.retractedGUIDs ?? [] });
  try { localStorage.setItem(THREAD_INVALIDATION_KEY, marker); } catch { /* use session marker */ }
  try { sessionStorage.setItem(THREAD_INVALIDATION_KEY, marker); } catch { /* memory remains empty */ }
  clearThread();
}

export function clearThreadInvalidation(): void {
  try { localStorage.removeItem(THREAD_INVALIDATION_KEY); } catch { /* fail closed */ }
  try { sessionStorage.removeItem(THREAD_INVALIDATION_KEY); } catch { /* fail closed */ }
}

export function clearThread(): void {
  try {
    localStorage.removeItem(THREAD_KEY);
  } catch {
    // Nothing cached to clear.
  }
}
