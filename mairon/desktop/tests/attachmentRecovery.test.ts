import { test } from "node:test";
import assert from "node:assert/strict";
import {
  REATTACH_ERROR,
  matchOriginalAttachments,
  originalIdentities,
  snapshotAttachments,
  isRecoverable,
  needsRecovery,
  relinkProblem,
  requiredDraftFiles,
  requiredFileCount,
  restoreBlock,
  restoredFilesBlock,
  restoredQuote,
  retryBlock,
} from "../src/attachmentRecovery.ts";
import type { ChatTurn } from "../src/chatState.ts";

const turn = (patch: Partial<ChatTurn> = {}): ChatTurn => ({
  id: "t1",
  lane: "mac",
  text: "Queued draft whose file is gone",
  state: "queued",
  createdAt: 1,
  attachmentName: "synthetic-missing.txt",
  attachmentNames: ["synthetic-missing.txt"],
  revision: "rev-mac-1",
  ...patch,
});
const mac = { id: "mac", name: "Mac", online: true, revision: "rev-mac-1", attachments: true };
const file = (size = 5, name = "replacement.txt") => ({ name, type: "text/plain", size });
const kind = () => "file";

test("only local, unsent turns with missing bytes need recovery", () => {
  assert.equal(requiredFileCount(turn()), 1);
  assert.equal(requiredFileCount(turn({ attachmentNames: ["a", "b"] })), 2);
  assert.equal(needsRecovery(turn(), 0, false, false), true);
  assert.equal(needsRecovery(turn(), 1, false, false), false, "bytes still in memory");
  assert.equal(needsRecovery(turn(), 1, true, false), true, "relinked stays offered");
  assert.equal(needsRecovery(turn(), 0, false, true), false, "in flight");
  assert.equal(needsRecovery(turn({ attachmentName: undefined, attachmentNames: undefined }), 0, false, false), false);
  assert.equal(needsRecovery(turn({ state: "not_sent", error: REATTACH_ERROR }), 0, false, false), true);
  for (const state of ["sending", "uncertain", "pending", "replied"] as const)
    assert.equal(isRecoverable(turn({ state }), false), false, state);
  assert.equal(isRecoverable(turn({ state: "not_sent", error: "Relay refused" }), false), false);
});

test("relinking requires complete, accepted replacement bytes", () => {
  const check = (files: ReturnType<typeof file>[], dest: object | undefined = mac) =>
    relinkProblem(turn(), dest as typeof mac, files, 10, 32 * 1024 * 1024, kind);
  assert.equal(check([file()]), "");
  assert.match(check([]), /exactly one/);
  assert.match(check([file(), file()]), /exactly one/);
  assert.equal(check([file(0)]), "replacement.txt is empty. Choose the original file again. Nothing was attached.");
  assert.match(check([file(33 * 1024 * 1024)]), /32 MB/);
  assert.match(check([file()], { ...mac, attachments: false }), /no longer accepts/);
  assert.match(relinkProblem(turn(), undefined, [file()], 10, 32 * 1024 * 1024, kind), /no longer accepts/);
  assert.match(check([file()], { ...mac, attachment_kinds: ["image"] }), /type/);
  assert.equal(check([file()], { ...mac, revision: "rev-mac-2" }), "", "relink is local even on a stale binding");
});

test("retry is bound to the original destination and revision", () => {
  assert.equal(retryBlock(turn(), mac, 1), "");
  assert.match(retryBlock(turn(), mac, 0), /Reattach/);
  assert.match(retryBlock(turn(), { ...mac, revision: "rev-mac-2" }, 1), /destination changed/);
  assert.match(retryBlock(turn(), undefined, 1), /destination changed/);
  assert.match(retryBlock(turn({ revision: undefined }), { ...mac, revision: undefined }, 1), /destination changed/);
  assert.match(retryBlock(turn(), { ...mac, id: "other" }, 1), /destination changed/);
  assert.match(retryBlock(turn(), { ...mac, online: false }, 1), /offline/);
});

test("restore never overwrites a newer draft or retargets a stale binding", () => {
  const empty = { text: "", uploads: 0, quote: null };
  assert.equal(restoreBlock(turn(), mac, empty), "");
  assert.equal(restoreBlock(turn(), { ...mac, online: false }, empty), "", "offline is fine");
  assert.match(restoreBlock(turn(), mac, { ...empty, text: "newer" }), /newer draft/);
  assert.match(restoreBlock(turn(), mac, { ...empty, text: " " }), /newer draft/, "even whitespace");
  assert.match(restoreBlock(turn(), mac, { ...empty, uploads: 1 }), /newer draft/);
  assert.match(restoreBlock(turn(), mac, { ...empty, quote: { lane: "mac", kind: "message_id", id: "m", text: "q" } }), /newer draft/);
  assert.match(restoreBlock(turn(), { ...mac, revision: "rev-mac-2" }, empty), /destination changed/);
  assert.equal(restoredQuote(turn()), null);
  assert.deepEqual(
    restoredQuote(turn({ replyTo: { lane: "mac", kind: "message_id", id: "m1" }, replyText: "q", replyRevision: "rev-mac-1" })),
    { lane: "mac", kind: "message_id", id: "m1", text: "q", revision: "rev-mac-1" },
  );
});

test("a restored draft keeps its file requirement until files are chosen or dropped", () => {
  assert.equal(restoredFilesBlock(undefined, 0), "");
  assert.equal(restoredFilesBlock([], 0), "");
  assert.equal(restoredFilesBlock(["a.txt"], 1), "");
  assert.equal(restoredFilesBlock(["a.txt"], 0),
    "This message needs its file again: a.txt. Choose it, or drop the files to send text only.");
  assert.match(restoredFilesBlock(["a.txt", "b.txt"], 1), /needs its 2 files again: a\.txt, b\.txt\. Choose them/);
  assert.match(restoredFilesBlock(["a.txt"], 2), /Remove the extra files/);
  assert.deepEqual(requiredDraftFiles(["a", 3, "", null, "b"]), ["a", "b"]);
  assert.deepEqual(requiredDraftFiles("a"), []);
  assert.equal(restoredFilesBlock("not-a-list", 0), "", "malformed storage never blocks forever");
});


test("file verification binds exact bytes and original order, not the file shape", async () => {
  const first = new File(["one"], "same.txt", { type: "text/plain" });
  const second = new File(["two"], "other.txt", { type: "text/plain" });
  const wrong = new File(["bad"], "same.txt", { type: "text/plain" });
  const originals = await snapshotAttachments([first, second], kind);
  const expected = originals.map(item => item.identity);
  assert.equal(originalIdentities(undefined, 2), null, "legacy rows cannot claim original bytes");
  assert.equal(originalIdentities([{ ...expected[0], sha256: "invalid" }, expected[1]], 2), null);
  assert.deepEqual(originalIdentities(expected, 2), expected);
  assert.equal(matchOriginalAttachments(expected, await snapshotAttachments([wrong, second], kind)), null);
  const verified = matchOriginalAttachments(expected, await snapshotAttachments([second, first], kind));
  assert.deepEqual(await Promise.all(verified!.map(item => item.file.text())), ["one", "two"]);
  assert.equal(matchOriginalAttachments(expected, [originals[0], originals[0]]), null);
});
