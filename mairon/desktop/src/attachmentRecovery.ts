import type { ChatTurn, ReplyQuote } from "./chatState.ts";

// A queued attachment's bytes live only in page memory, so a reopened page
// keeps the message and file names but not the files. This local guard
// message marks a turn that never reached the relay and can be recovered.
export const REATTACH_ERROR = "Reattach every file before sending.";

export type RecoveryDestination = {
  id: string;
  name?: string;
  online?: boolean;
  revision?: string;
  attachments?: boolean;
  attachment_kinds?: string[];
};

export type RecoveryFile = { name: string; type: string; size: number };

export type ComposerSnapshot = {
  text: string;
  uploads: number;
  quote: ReplyQuote | null;
};

export function requiredFileCount(turn: ChatTurn): number {
  return turn.attachmentNames?.length ?? (turn.attachmentName ? 1 : 0);
}

// Only a queued turn, or one the local guard stopped before any request, is
// recoverable. Uncertain, sending, pending and relay-refused turns never are.
export function isRecoverable(turn: ChatTurn, inFlight: boolean): boolean {
  return (
    !inFlight &&
    requiredFileCount(turn) > 0 &&
    (turn.state === "queued" ||
      (turn.state === "not_sent" && turn.error === REATTACH_ERROR))
  );
}

export function needsRecovery(
  turn: ChatTurn,
  localFiles: number,
  relinked: boolean,
  inFlight: boolean,
): boolean {
  return (
    isRecoverable(turn, inFlight) &&
    (localFiles !== requiredFileCount(turn) || relinked)
  );
}

export function destinationChanged(
  turn: ChatTurn,
  destination: RecoveryDestination | undefined,
): boolean {
  return !destination || destination.revision !== turn.revision;
}

export function relinkProblem(
  turn: ChatTurn,
  destination: RecoveryDestination | undefined,
  files: RecoveryFile[],
  limit: number,
  totalLimit: number,
  kindOf: (file: RecoveryFile) => string,
): string {
  const required = requiredFileCount(turn);
  // Relinking is local only, so it is allowed on a stale binding; retry is not.
  if (!destination?.attachments)
    return "This destination no longer accepts attachments. Nothing was attached.";
  if (files.length !== required)
    return required === 1
      ? "Choose exactly one file to replace the missing one."
      : `Choose exactly ${required} files to replace the missing ones.`;
  if (files.length > limit)
    return "This destination no longer accepts this many attachments. Nothing was attached.";
  const allowed = destination.attachment_kinds ?? ["image", "video", "file"];
  if (files.some((file) => !allowed.includes(kindOf(file))))
    return "This destination does not accept every selected attachment type.";
  const empty = files.filter((file) => file.size <= 0);
  if (empty.length)
    return (empty.length === 1 ? empty[0].name + " is empty." : "Some selected files are empty.") +
      " Choose the original file again. Nothing was attached.";
  if (files.reduce((total, file) => total + file.size, 0) > totalLimit)
    return "Attachments must total 32 MB or less. Nothing was attached.";
  return "";
}

// Retry needs every file present, the same destination binding, and a
// destination that is online. Anything else keeps the message local.
export function retryBlock(
  turn: ChatTurn,
  destination: RecoveryDestination | undefined,
  localFiles: number,
): string {
  if (localFiles !== requiredFileCount(turn))
    return "Reattach every file before retrying.";
  if (destinationChanged(turn, destination))
    return "The destination changed after this message was queued. Nothing was sent.";
  if (!destination?.online)
    return (destination?.name || turn.lane) + " is offline. Retry when it is available.";
  return "";
}

// Restoring moves the text (and reply target) back into the same lane's
// composer. It never overwrites anything already typed or attached there,
// and never retargets text queued for an earlier destination binding.
export function restoreBlock(
  turn: ChatTurn,
  destination: RecoveryDestination | undefined,
  composer: ComposerSnapshot,
): string {
  if (destinationChanged(turn, destination))
    return "The destination changed after this message was queued, so it can't go back to the composer. Copy the text or remove the message.";
  if (composer.text || composer.uploads > 0 || composer.quote)
    return "The composer already has a newer draft. Send or clear it first.";
  return "";
}

export function restoredQuote(turn: ChatTurn): ReplyQuote | null {
  return turn.replyTo && turn.replyText
    ? { ...turn.replyTo, text: turn.replyText, revision: turn.replyRevision }
    : null;
}

// A message restored without its file bytes still needs its files. The
// requirement is stored with the restored draft and survives a reload.
export function requiredDraftFiles(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((name): name is string => typeof name === "string" && name.length > 0)
    : [];
}

export function restoredFilesBlock(required: unknown, uploads: number): string {
  const names = requiredDraftFiles(required);
  if (!names.length || uploads === names.length) return "";
  return (names.length === 1
    ? "This message needs its file again: " + names[0] + "."
    : "This message needs its " + names.length + " files again: " + names.join(", ") + ".") +
    (uploads > names.length
      ? " Remove the extra files, or drop the files to send text only."
      : " Choose " + (names.length === 1 ? "it" : "them") + ", or drop the files to send text only.");
}
