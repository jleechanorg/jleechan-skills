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
};

const HISTORY_KEY = "mairon.desktop.chat.v1";
const COMPOSER_KEY = "mairon.desktop.composer.v1";

export type ComposerState = {
  drafts: Record<string, LaneDraft>;
  quotes: Record<string, ReplyQuote | null>;
};

export function loadComposer(): ComposerState {
  try {
    const value: unknown = JSON.parse(
      localStorage.getItem(COMPOSER_KEY) ?? "{}",
    );
    if (!value || typeof value !== "object") return { drafts: {}, quotes: {} };
    const candidate = value as Partial<ComposerState>;
    return {
      drafts:
        candidate.drafts && typeof candidate.drafts === "object"
          ? candidate.drafts
          : {},
      quotes:
        candidate.quotes && typeof candidate.quotes === "object"
          ? candidate.quotes
          : {},
    };
  } catch {
    return { drafts: {}, quotes: {} };
  }
}

export function saveComposer(value: ComposerState): void {
  try {
    localStorage.setItem(COMPOSER_KEY, JSON.stringify(value));
  } catch {
    // Keep typing responsive if local storage is full or disabled.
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
