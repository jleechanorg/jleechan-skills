/** Read-only projection. Receipts must arrive from the paired, trusted producer, never chat text. */
export interface AssistantRegistration {
  readonly revision: string;
  /** An opaque binding issued for this registered account, never an email or a credential. */
  readonly accountBinding: string;
}

export interface AssistantRosterEntry {
  readonly id: string;
  readonly name: string;
  readonly registration: AssistantRegistration | null;
}

type Verification = AssistantRegistration & {
  readonly assistantId: string;
  /** Unix time in milliseconds observed by the producer, never the load time. */
  readonly observedAt: number;
  readonly expiresAt: number;
};

export type AssistantWorkReceipt = Verification & {
  readonly work: { readonly state: "working"; readonly title: string } | { readonly state: "idle" };
};
export type AssistantRoomReceipt = Verification & { readonly url: string };

export type AssistantHandoffs = { unconfirmed: number; awaitingReply: number; replyRecorded: number };

export interface AssistantDirectoryRow {
  readonly id: string;
  readonly name: string;
  readonly registration: "registered" | "not-registered";
  readonly work:
    | { readonly state: "working"; readonly title: string }
    | { readonly state: "idle" | "stale" | "unknown" };
  readonly lastVerifiedAt: number | null;
  readonly room: string | null;
  readonly handoffs?: AssistantHandoffs;
}

function matches(receipt: Verification, entry: AssistantRosterEntry, now: number): boolean {
  return entry.registration !== null && receipt.assistantId === entry.id &&
    receipt.revision === entry.registration.revision && receipt.accountBinding === entry.registration.accountBinding &&
    Number.isSafeInteger(receipt.observedAt) && receipt.observedAt >= 0 && receipt.observedAt <= now &&
    Number.isSafeInteger(receipt.expiresAt) && receipt.expiresAt > receipt.observedAt;
}

/** Same-time conflicts must never depend on array ordering. Identical retries are harmless. */
function latest<T extends Verification>(receipts: readonly T[], entry: AssistantRosterEntry, now: number,
  identity: (candidate: T) => string): T | null {
  let chosen: T | null = null;
  let conflict = false;
  for (const receipt of receipts) {
    if (!matches(receipt, entry, now)) continue;
    if (!chosen || receipt.observedAt > chosen.observedAt) {
      chosen = receipt;
      conflict = false;
    } else if (receipt.observedAt === chosen.observedAt && identity(receipt) !== identity(chosen)) {
      conflict = true;
    }
  }
  return conflict ? null : chosen;
}

function allowedRoom(raw: string, roomOrigins: ReadonlySet<string>): string | null {
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "https:" || parsed.username || parsed.password || !roomOrigins.has(parsed.origin)) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export function projectAssistantDirectory({ roster, workReceipts, roomReceipts, now, roomOrigins }: {
  readonly roster: readonly AssistantRosterEntry[];
  readonly workReceipts: readonly AssistantWorkReceipt[];
  readonly roomReceipts: readonly AssistantRoomReceipt[];
  readonly now: number;
  readonly roomOrigins: ReadonlySet<string>;
}): AssistantDirectoryRow[] {
  return roster.map((entry): AssistantDirectoryRow => {
    const work = latest(workReceipts, entry, now, (receipt) => JSON.stringify([
      receipt.expiresAt, receipt.work.state, receipt.work.state === "working" ? receipt.work.title : null,
    ]));
    const room = latest(roomReceipts, entry, now, (receipt) => JSON.stringify([receipt.expiresAt, receipt.url]));
    const visibleWork: AssistantDirectoryRow["work"] = !work ? { state: "unknown" }
      : work.expiresAt <= now ? { state: "stale" }
      : work.work.state === "idle" ? { state: "idle" } : { state: "working", title: work.work.title };
    return {
      id: entry.id,
      name: entry.name,
      registration: entry.registration ? "registered" : "not-registered",
      work: visibleWork,
      lastVerifiedAt: work?.observedAt ?? null,
      room: room && room.expiresAt > now ? allowedRoom(room.url, roomOrigins) : null,
    };
  });
}

/** Paired roster and exact-room handoffs. It has no verified active-task or room-link source. */
export function parsePairedAssistantDirectory(input: unknown): AssistantDirectoryRow[] {
  if (typeof input !== "object" || input === null || !("assistants" in input) || !Array.isArray(input.assistants)
    || input.assistants.length > 1024) throw new Error("Invalid assistant directory");
  const ids = new Set<string>();
  return input.assistants.map((row: unknown): AssistantDirectoryRow => {
    if (typeof row !== "object" || row === null || !("id" in row) || typeof row.id !== "string"
      || !/^[a-zA-Z0-9_-]{1,128}$/.test(row.id) || ids.has(row.id)
      || !("name" in row) || typeof row.name !== "string" || !row.name.trim() || row.name.length > 512
      || !("registered" in row) || typeof row.registered !== "boolean") throw new Error("Invalid assistant row");
    ids.add(row.id);
    let handoffs: AssistantHandoffs | undefined;
    if (row.registered && "handoffs" in row && typeof row.handoffs === "object" && row.handoffs !== null) {
      const counts = row.handoffs as Record<string, unknown>;
      const { unconfirmed, awaitingReply, replyRecorded } = counts;
      const count = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
      if (count(unconfirmed) && count(awaitingReply) && count(replyRecorded)) handoffs = { unconfirmed, awaitingReply, replyRecorded };
    }
    return { id: row.id, name: row.name, registration: row.registered ? "registered" : "not-registered",
      work: { state: "unknown" }, lastVerifiedAt: null, room: null, ...(handoffs ? { handoffs } : {}) };
  });
}
