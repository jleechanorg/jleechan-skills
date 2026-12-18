import {
  Clock3,
  FilePlus2,
  Image as ImageIcon,
  LoaderCircle,
  Paperclip,
  RefreshCw,
  Reply,
  Send,
  ShieldAlert,
  Video,
  X,
} from "lucide-react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ChangeEvent } from "react";
import { chat, media } from "./api";
import { BrowserShortcuts } from "./BrowserShortcuts";
import { ChatLinkText } from "./ChatLinkText";
import { ImagePreview, ThreadMessages } from "./ThreadMessages";
import {
  ChatReplyTarget,
  ChatMedia,
  ChatTurn,
  LaneDraft,
  ReplyQuote,
  ThreadMode,
  ThreadState,
  clearThread,
  emptyThread,
  failedDeliveryState,
  loadComposer,
  loadThread,
  loadTurns,
  mergeThread,
  mergeTurn,
  parseThreadPage,
  saveComposer,
  saveThread,
  saveTurns,
  threadList,
  uncoveredTurns,
  withoutTurn,
} from "./chatState";
import {
  REATTACH_ERROR,
  ORIGINAL_IDENTITY_MISSING,
  WRONG_ORIGINAL_FILES,
  destinationChanged,
  isRecoverable,
  matchOriginalAttachments,
  originalIdentities,
  needsRecovery as turnNeedsRecovery,
  relinkProblem,
  requiredFileCount,
  restoreBlock,
  restoredFilesBlock,
  restoredQuote,
  retryBlock,
  snapshotAttachments,
} from "./attachmentRecovery";
import "./chat.css";
import {AppConversation} from "./AppConversation";

type Lane = {
  revision?: string;
  id: string;
  name: string;
  kind: string;
  online: boolean;
  attachments?: boolean;
  multiple_attachments?: boolean;
  max_attachments?: number;
  attachment_kinds?: string[];
  threaded_replies?: boolean;
  app_history?: boolean;
  account_name?: string;
  account_email?: string;
};
type TurnResponse = {
  id: string;
  lane?: string;
  text: string;
  reply?: string | null;
  state: "pending" | "replied" | "uncertain";
  media?: ChatMedia[];
  message_id?: string;
  reply_id?: string;
  reply_to?: ChatReplyTarget;
};
type AttachmentInput = { kind: string; name: string; data: string };
type DeliveryError = Error & { notSent?: boolean };
type Upload = { file: File; preview?: string };
type FilePreview = { mime: string; size: number; text: string | null; truncated: boolean };

const ATTACHMENT_LIMIT = 32 * 1024 * 1024;
const ATTACHMENT_COUNT_LIMIT = 20;

function attachmentLimit(lane?: Lane): number {
  if (!lane?.attachments) return 0;
  const limit = lane.max_attachments;
  return lane.multiple_attachments === true && typeof limit === "number" &&
    Number.isSafeInteger(limit) && limit > 0 ? Math.min(limit, ATTACHMENT_COUNT_LIMIT) : 1;
}

function countNotice(limit: number): string {
  return limit === 1 ? "This destination supports one attachment per message." :
    `A message can contain at most ${limit} attachments.`;
}
const TEXT_PREVIEW_LIMIT = 12_000;
const POLL_MIN = 500;
const POLL_MAX = 30000;
const POLL_ERROR_MIN = 2000;
const THREAD_LANE = "instinct";
const THREAD_STALE_MS = 60_000;

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        window.clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

function foreground(signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (!document.hidden) return resolve();
    const done = () => {
      document.removeEventListener("visibilitychange", check);
      resolve();
    };
    const check = () => {
      if (!document.hidden) done();
    };
    document.addEventListener("visibilitychange", check);
    signal.addEventListener("abort", done, { once: true });
  });
}

type Children = {
  children?: React.ReactNode;
  className?: string;
  accessibilityLabel?: string;
  "data-testid"?: string;
  role?: string;
};
type PressableProps = Children & {
  onPress?: () => void;
  disabled?: boolean;
  accessibilityLabel?: string;
  accessibilityRole?: string;
  accessibilityState?: { selected?: boolean };
};

function View({ children, className, accessibilityLabel, "data-testid": testID, role }: Children) {
  return (
    <div className={className} aria-label={accessibilityLabel} data-testid={testID} role={role}>
      {children}
    </div>
  );
}

function Text({
  children,
  className,
  numberOfLines,
  "data-testid": testID,
  role,
}: Children & { numberOfLines?: number }) {
  const style = numberOfLines
    ? ({
        display: "-webkit-box",
        overflow: "hidden",
        WebkitBoxOrient: "vertical",
        WebkitLineClamp: numberOfLines,
      } as React.CSSProperties)
    : undefined;
  return (
    <span className={className} style={style} data-testid={testID} role={role}>
      {children}
    </span>
  );
}

function Pressable(props: PressableProps) {
  return (
    <button
      type="button"
      className={props.className}
      onClick={props.onPress}
      disabled={props.disabled}
      aria-label={props.accessibilityLabel}
      role={props.accessibilityRole}
      aria-selected={props.accessibilityState?.selected}
      data-testid={props["data-testid"]}
    >
      {props.children}
    </button>
  );
}

function Image({
  source,
  className,
  accessibilityLabel,
}: {
  source: { uri: string };
  className?: string;
  accessibilityLabel?: string;
}) {
  return (
    <img
      src={source.uri}
      className={className}
      alt={accessibilityLabel ?? ""}
    />
  );
}

type ScrollHandle = { scrollToEnd: (options?: { animated?: boolean }) => void };
const ScrollView = forwardRef<
  ScrollHandle,
  Children & { contentContainerClassName?: string }
>(({ children, className, contentContainerClassName }, ref) => {
  const node = useRef<HTMLDivElement>(null);
  useImperativeHandle(ref, () => ({
    scrollToEnd: (options) =>
      node.current?.scrollTo({
        top: node.current.scrollHeight,
        behavior: options?.animated ? "smooth" : "auto",
      }),
  }));
  return (
    <div ref={node} className={className}>
      <div className={contentContainerClassName}>{children}</div>
    </div>
  );
});

function TextInput(props: {
  className?: string;
  value: string;
  onChangeText: (value: string) => void;
  onSubmitEditing?: () => void;
  placeholder?: string;
  multiline?: boolean;
  maxLength?: number;
  accessibilityLabel?: string;
}) {
  return (
    <textarea
      className={props.className}
      value={props.value}
      onChange={(event) => props.onChangeText(event.currentTarget.value)}
      onKeyDown={(event) => {
        if (
          event.key === "Enter" &&
          !event.shiftKey &&
          !event.nativeEvent.isComposing
        ) {
          event.preventDefault();
          props.onSubmitEditing?.();
        }
      }}
      placeholder={props.placeholder}
      maxLength={props.maxLength}
      aria-label={props.accessibilityLabel}
      rows={1}
    />
  );
}

function newId(): string {
  return (
    globalThis.crypto?.randomUUID?.() ??
    Date.now().toString(16) +
      "-" +
      Math.random().toString(16).slice(2, 10) +
      "-4000-8000-" +
      Math.random().toString(16).slice(2, 14)
  );
}

function fileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read this file."));
    reader.onload = () => {
      if (typeof reader.result !== "string")
        return reject(new Error("Could not read this file."));
      const value = reader.result.split(",", 2)[1];
      if (!value) return reject(new Error("Could not encode this file."));
      resolve(value);
    };
    reader.readAsDataURL(file);
  });
}

function attachmentKind(file: File): string {
  if (file.type.startsWith("image/")) return "image";
  if (file.type.startsWith("video/")) return "video";
  if (file.type) return "file";
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (["png", "jpg", "jpeg", "gif", "webp", "heic"].includes(extension ?? ""))
    return "image";
  if (["mp4", "mov", "webm"].includes(extension ?? "")) return "video";
  return "file";
}

async function inspectTextFile(blob: Blob): Promise<{ text: string | null; truncated: boolean }> {
  if (blob.type.toLowerCase() !== "application/octet-stream")
    return { text: null, truncated: false };
  try {
    const decoded = new TextDecoder("utf-8", { fatal: true }).decode(
      await blob.arrayBuffer(),
    );
    if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(decoded))
      return { text: null, truncated: false };
    return {
      text: decoded.slice(0, TEXT_PREVIEW_LIMIT),
      truncated: decoded.length > TEXT_PREVIEW_LIMIT,
    };
  } catch {
    return { text: null, truncated: false };
  }
}

function formatFileSize(size: number): string {
  if (size < 1024) return `${size} bytes`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function safeMimeType(value?: unknown): string {
  const normalized = typeof value === "string" ? value.trim().toLowerCase() : "";
  return normalized && /^[a-z0-9!#$&^_.+-]+\/[a-z0-9!#$&^_.+-]+$/.test(normalized)
    ? normalized
    : "application/octet-stream";
}

function formatTime(timestamp: number): string {
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(timestamp);
}

export default function Chat({ icon }: { icon: string }) {
  const [lanes, setLanes] = useState<Lane[]>([]);
  const lanesRef = useRef(lanes);
  const [selectedLane, setSelectedLane] = useState("instinct");
  const [savedSelected, setSavedSelected] = useState(false);
  const [appRefresh, setAppRefresh] = useState(0);
  const [relayReachable, setRelayReachable] = useState(false);
  const laneRead = useRef(0);
  const [turns, setTurns] = useState<Record<string, ChatTurn[]>>(() =>
    loadTurns(),
  );
  const [drafts, setDrafts] = useState<Record<string, LaneDraft>>(
    () => loadComposer(turns).drafts,
  );
  const [quotes, setQuotes] = useState<Record<string, ReplyQuote | null>>(
    () => loadComposer(turns).quotes,
  );
  const [uploads, setUploads] = useState<Record<string, Upload[]>>({});
  const composerRef = useRef({ drafts, quotes, uploads, selectedLane });
  composerRef.current = { drafts, quotes, uploads, selectedLane };
  const preparingSend = useRef(false);
  const relinking = useRef(new Map<string, symbol>());
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [filePreviews, setFilePreviews] = useState<Record<string, FilePreview>>({});
  const [mediaErrors, setMediaErrors] = useState<Record<string, boolean>>({});
  const [loadingLanes, setLoadingLanes] = useState(true);
  const [laneError, setLaneError] = useState("");
  const [sendError, setSendError] = useState("");
  const [composerSaveFailed, setComposerSaveFailed] = useState(false);
  const [attachmentNotice, setAttachmentNotice] = useState("");
  const [dropping, setDropping] = useState(false);
  const dropDepth = useRef(0);
  const outgoingImages = useRef(new Map<string, (string | undefined)[]>());
  const [thread, setThread] = useState<ThreadState>(() => loadThread());
  const [threadSupported, setThreadSupported] = useState(true);
  const [threadStale, setThreadStale] = useState(false);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const threadRef = useRef(thread);

  // Every writer goes through commitTurns, so the ref is always the newest turns even
  // before React renders; a handler in the same task never builds on a stale copy.
  const turnsRef = useRef(turns);
  const commitTurns = useCallback((change: (current: typeof turns) => typeof turns) => {
    const current = turnsRef.current;
    const next = change(current);
    if (next === current) return;
    turnsRef.current = next;
    setTurns(next);
  }, []);
  const mediaUrlsRef = useRef(mediaUrls);
  const filePreviewsRef = useRef(filePreviews);
  const mediaInflightRef = useRef(new Set<string>());
  const objectUrlsRef = useRef(new Set<string>());
  const mountedRef = useRef(true);
  const scrollRef = useRef<ScrollHandle>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const lane = lanes.find((item) => item.id === selectedLane);
  const savedLane = lanes.find(item => item.id === "instinct" && item.app_history === true && item.revision);
  const savedOpen = !!savedLane && selectedLane === "instinct" && savedSelected;
  const laneTurns = turns[selectedLane] ?? [];
  const threadMode = selectedLane === THREAD_LANE && threadSupported;
  const threadItems = useMemo(
    () => (threadMode ? threadList(thread) : []),
    [thread, threadMode],
  );
  const visibleTurns = threadMode ? uncoveredTurns(laneTurns, thread) : laneTurns;
  const lastReply = laneTurns.at(-1)?.reply;
  const lastThreadGuid = threadItems.at(-1)?.guid;
  useEffect(() => {
    scrollRef.current?.scrollToEnd({ animated: false });
  }, [selectedLane, lastReply, laneTurns.length, lastThreadGuid]);
  const text = drafts[selectedLane]?.text ?? "";
  const quote = quotes[selectedLane] ?? null;
  const laneUploads = uploads[selectedLane] ?? [];
  const limit = attachmentLimit(lane);
  const resetDrop = () => { dropDepth.current = 0; setDropping(false); };
  useEffect(() => {
    resetDrop();
    setAttachmentNotice("");
  }, [selectedLane]);
  const hasUpload = laneUploads.length > 0;
  const messageText = text.trim();
  const uploadKinds = lane?.attachment_kinds ??
    (lane?.attachments ? ["image", "video", "file"] : []);
  const uploadLimitError = laneUploads.some(
    (item) => !uploadKinds.includes(attachmentKind(item.file)),
  )
    ? "This destination does not accept every selected attachment type."
    : laneUploads.length > limit && limit > 0
      ? countNotice(limit)
      : null;
  const attachmentCapabilityNotice = !lane
    ? ""
    : !lane.attachments
      ? "Attachments are unavailable for this destination."
      : [
          limit > 1 ? `Up to ${limit} attachments per message.` : "One attachment per message.",
          lane.attachment_kinds &&
          lane.attachment_kinds.length < 3
            ? "Accepts " +
              lane.attachment_kinds.join(" and ") +
              " attachments."
            : "",
        ]
          .filter(Boolean)
          .join(" ");
  const replyLimitError = quote
    ? lane?.threaded_replies !== true
      ? "This destination cannot send a native threaded reply. Cancel the reply to start a new message."
      : quote.lane !== selectedLane
        ? "The reply belongs to another conversation. Cancel it before sending."
        : quote.revision !== lane.revision
          ? "The destination changed. Refresh this conversation and choose the reply again."
          : null
    : null;
  const canCompose = Boolean(messageText || hasUpload);
  const requiredNames = drafts[selectedLane]?.requiredAttachments;
  const missingFilesError = requiredNames?.length && !originalIdentities(drafts[selectedLane]?.requiredAttachmentIdentities, requiredNames.length)
    ? "Original file identity is unavailable. Drop the unavailable files to send text only."
    : restoredFilesBlock(requiredNames, laneUploads.length);
  const canSend =
    canCompose && !uploadLimitError && !replyLimitError && !missingFilesError && Boolean(lane);
  const queuedFiles = useRef(new Map<string, File[]>());
  // Turns whose files were chosen again after their bytes were lost.
  const [reattached, setReattached] = useState<Record<string, true>>({});
  const [recoveryNotices, setRecoveryNotices] = useState<Record<string, string>>({});
  // A retry waits for a second, explicit confirmation bound to this revision.
  const [confirmingRetry, setConfirmingRetry] = useState<Record<string, string>>({});
  const dispatching = useRef(new Set<string>());
  const pollState = useRef(new Map<string, number>());
  const mediaRetry = (key: string) => {
    setMediaUrls((current) => {
      const oldUrl = current[key];
      if (oldUrl) {
        URL.revokeObjectURL(oldUrl);
        objectUrlsRef.current.delete(oldUrl);
      }
      const next = { ...current };
      delete next[key];
      mediaUrlsRef.current = next;
      return next;
    });
    setMediaErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
    setFilePreviews((current) => {
      const next = { ...current };
      delete next[key];
      filePreviewsRef.current = next;
      return next;
    });
  };
  const mediaFailed = (key: string) => {
    setMediaUrls((current) => {
      const oldUrl = current[key];
      if (oldUrl) {
        URL.revokeObjectURL(oldUrl);
        objectUrlsRef.current.delete(oldUrl);
      }
      const next = { ...current };
      delete next[key];
      mediaUrlsRef.current = next;
      return next;
    });
    setMediaErrors((current) => ({ ...current, [key]: true }));
  };
  useEffect(() => {
    mediaUrlsRef.current = mediaUrls;
  }, [mediaUrls]);
  useEffect(() => {
    filePreviewsRef.current = filePreviews;
  }, [filePreviews]);
  useEffect(() => {
    saveTurns(turns);
  }, [turns]);
  useEffect(() => {
    setComposerSaveFailed(!saveComposer({ drafts, quotes }));
  }, [drafts, quotes]);

  const applyThread = useCallback((page: unknown, mode: ThreadMode) => {
    const next = mergeThread(threadRef.current, parseThreadPage(page), mode);
    threadRef.current = next;
    setThread(next);
    saveThread(next);
  }, []);

  useEffect(() => {
    if (selectedLane !== THREAD_LANE || !threadSupported || savedOpen) return;
    const controller = new AbortController();
    const { signal } = controller;
    const run = async () => {
      let delay = POLL_ERROR_MIN;
      let lastSync = Date.now();
      let catchUp = false;
      while (!signal.aborted) {
        if (document.hidden) {
          await foreground(signal);
          catchUp = Date.now() - lastSync > THREAD_STALE_MS;
          continue;
        }
        const cursor = threadRef.current.after;
        const mode: ThreadMode = catchUp || !cursor ? "newest" : "after";
        try {
          const page = await chat<unknown>(
            {
              op: "thread",
              lane: THREAD_LANE,
              limit: catchUp ? 200 : 100,
              ...(mode === "after" ? { after: cursor, wait_ms: 6000 } : {}),
            },
            signal,
          );
          if (signal.aborted) break;
          applyThread(page, mode);
          catchUp = false;
          lastSync = Date.now();
          delay = POLL_ERROR_MIN;
          setThreadStale(false);
        } catch (error) {
          if (signal.aborted) break;
          const failure = error as { status?: number; body?: { error?: string } };
          if (failure.status === 400 && failure.body?.error === "invalid operation") {
            setThreadSupported(false);
            break;
          }
          setThreadStale(true);
          await pause(delay, signal);
          delay = Math.min(POLL_MAX, delay * 2);
        }
      }
    };
    void run();
    return () => controller.abort();
  }, [selectedLane, threadSupported, savedOpen, applyThread]);

  const loadEarlier = async () => {
    const cursor = threadRef.current.before;
    if (!cursor || loadingEarlier) return;
    setLoadingEarlier(true);
    try {
      applyThread(
        await chat<unknown>({ op: "thread", lane: THREAD_LANE, before: cursor, limit: 100 }),
        "before",
      );
    } catch {
      setThreadStale(true);
    } finally {
      setLoadingEarlier(false);
    }
  };

  const revision = lane?.revision;
  const revisionRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (selectedLane !== THREAD_LANE || !revision) return;
    if (revisionRef.current && revisionRef.current !== revision) {
      clearThread();
      threadRef.current = emptyThread();
      setThread(threadRef.current);
    }
    revisionRef.current = revision;
  }, [selectedLane, revision]);

  const refreshLanes = useCallback(async () => {
    const read = ++laneRead.current;
    try {
      const result = await chat<{ lanes: Lane[] }>({ op: "lanes" });
      if (read !== laneRead.current) return;
      if (!Array.isArray(result.lanes)) throw new Error("Invalid destinations");
      lanesRef.current = result.lanes;
      setLanes(result.lanes);
      setRelayReachable(true);
      setLaneError("");
    } catch {
      if (read !== laneRead.current) return;
      setRelayReachable(false);
      setLaneError("Destinations are unavailable. Drafts stay on this computer.");
    } finally {
      if (read === laneRead.current) setLoadingLanes(false);
    }
  }, []);

  useEffect(() => {
    void refreshLanes();
    const interval = window.setInterval(() => { void refreshLanes(); }, 15000);
    return () => { ++laneRead.current; window.clearInterval(interval); };
  }, [refreshLanes]);

  const updateTurn = useCallback(
    (laneId: string, id: string, change: Partial<ChatTurn>) => {
      commitTurns((current) => {
        const existing = current[laneId]?.find((turn) => turn.id === id);
        if (!existing) return current;
        return {
          ...current,
          [laneId]: current[laneId].map((turn) =>
            turn.id === id ? mergeTurn(existing, change) : turn,
          ),
        };
      });
    },
    [commitTurns],
  );
  const applyReceipt = useCallback(
    (laneId: string, id: string, result: TurnResponse) => {
      const change: Partial<ChatTurn> = { ...result };
      if (typeof result.message_id === "string") change.messageId = result.message_id;
      if (typeof result.reply_id === "string") change.replyId = result.reply_id;
      updateTurn(laneId, id, change);
    },
    [updateTurn],
  );

  useEffect(() => {
    let stopped = false;
    const poll = async (turn: ChatTurn) => {
      const { lane, id, text } = turn;
      const key = lane + ":" + id;
      if (pollState.current.has(key)) return;
      pollState.current.set(key, 1);
      let delay = POLL_MIN;
      try {
        while (!stopped) {
          await new Promise((resolve) => setTimeout(resolve, delay));
          if (
            stopped ||
            !turnsRef.current[lane]?.some(
              (t) => t.id === id && ["pending", "uncertain"].includes(t.state),
            )
          )
            break;
          try {
            const result = await chat<TurnResponse>({
              op: "status",
              lane,
              id,
              ...(lane === "instinct" ? { wait_ms: 6000 } : {}),
            });
            if (
              result.id !== id ||
              (result.lane && result.lane !== lane) ||
              result.text !== text
            )
              throw Error("Mismatched receipt");
            if (stopped) break;
            applyReceipt(lane, id, result);
            if (result.state === "replied") break;
            delay = lane === "instinct" ? POLL_MIN : 2200;
          } catch {
            delay = Math.min(POLL_MAX, Math.max(POLL_ERROR_MIN, delay * 2));
          }
        }
      } finally {
        pollState.current.delete(key);
      }
    };
    const timer = setInterval(() => {
      for (const messages of Object.values(turnsRef.current))
        for (const turn of messages) {
          if (turn.state === "uncertain" || turn.state === "pending")
            void poll(turn);
        }
    }, 250);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [applyReceipt]);

  useEffect(() => {
    for (const [laneId, items] of Object.entries(turns)) {
      if (laneId !== selectedLane) continue;
      for (const turn of items) {
        if (turn.state !== "replied") continue;
        for (const item of turn.media ?? []) {
          const key = laneId + ":" + turn.id + ":" + item.id;
          if (
            mediaUrlsRef.current[key] ||
            filePreviewsRef.current[key] ||
            mediaInflightRef.current.has(key) ||
            mediaErrors[key]
          )
            continue;
          mediaInflightRef.current.add(key);
          void media(laneId, turn.id, item.id)
            .then(async (blob) => {
              if (!mountedRef.current) return;
              if (item.kind === "file") {
                const preview = await inspectTextFile(blob);
                if (!mountedRef.current) return;
                const reportedSize = item.size;
                const info = {
                  mime: safeMimeType(item.mime || blob.type),
                  size:
                    Number.isSafeInteger(reportedSize) && (reportedSize ?? -1) >= 0
                      ? reportedSize!
                      : blob.size,
                  ...preview,
                };
                filePreviewsRef.current = {
                  ...filePreviewsRef.current,
                  [key]: info,
                };
                setFilePreviews((value) => ({ ...value, [key]: info }));
                return;
              }
              const url = URL.createObjectURL(blob);
              objectUrlsRef.current.add(url);
              mediaUrlsRef.current = { ...mediaUrlsRef.current, [key]: url };
              setMediaUrls((value) => ({ ...value, [key]: url }));
            })
            .catch(() => {
              if (mountedRef.current)
                setMediaErrors((value) => ({ ...value, [key]: true }));
            })
            .finally(() => {
              mediaInflightRef.current.delete(key);
            });
        }
      }
    }
  }, [turns, mediaErrors, selectedLane]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      objectUrlsRef.current.forEach(URL.revokeObjectURL);
      objectUrlsRef.current.clear();
      outgoingImages.current.clear();
    };
  }, []);

  const setDraft = (value: string) =>
    setDrafts((all) => ({
      ...all,
      [selectedLane]: {
        text: value,
        replyTo: all[selectedLane]?.replyTo ?? null,
        // Editing text never cancels a restored draft's file or destination binding.
        revision: all[selectedLane]?.revision,
        requiredAttachments: all[selectedLane]?.requiredAttachments,
        requiredAttachmentIdentities: all[selectedLane]?.requiredAttachmentIdentities,
        liveAttachmentSelection: all[selectedLane]?.liveAttachmentSelection,
      },
    }));

  // Persist even before hashing finishes: a reload in that window must not
  // silently turn a draft with selected files into a text-only message.
  const rememberComposerFiles = (laneId: string, currentRevision: string | undefined, files: File[]) => {
    const live = composerRef.current;
    const current = live.drafts[laneId];
    if (current?.requiredAttachments?.length) return true;
    const selection = files.length ? { names: files.map(file => file.name), revision: current?.liveAttachmentSelection ? current.liveAttachmentSelection.revision : currentRevision } : undefined;
    const next = { ...live.drafts, [laneId]: { ...current, text: current?.text ?? "", liveAttachmentSelection: selection } };
    if (!saveComposer({ drafts: next, quotes: live.quotes })) {
      setAttachmentNotice("Couldn’t save the attachment requirement. No changes were made.");
      return false;
    }
    composerRef.current = { ...live, drafts: next };
    setDrafts(next);
    if (selection) void snapshotAttachments(files, attachmentKind).then(snapshots => {
      const latest = composerRef.current;
      const existing = latest.drafts[laneId];
      if (!mountedRef.current || existing?.liveAttachmentSelection !== selection) return;
      const saved = { ...latest.drafts, [laneId]: { ...existing, liveAttachmentSelection: {
        ...selection, identities: snapshots.map(item => item.identity),
      } } };
      if (saveComposer({ drafts: saved, quotes: latest.quotes })) {
        composerRef.current = { ...latest, drafts: saved };
        setDrafts(saved);
      }
    }).catch(() => { /* the durable requirement remains, with no trusted fingerprints */ });
    return true;
  };
  const addFiles = (files: File[]) => {
    if (!files.length) return;
    if (!lane?.attachments) {
      setAttachmentNotice("Attachments are unavailable for this destination.");
      return;
    }
    const existing = uploads[selectedLane] ?? [];
    const allFiles = [...existing.map((item) => item.file), ...files];
    const allowed = lane.attachment_kinds ??
      (lane.attachments ? ["image", "video", "file"] : []);
    if (allFiles.length > limit) {
      setAttachmentNotice(countNotice(limit));
      return;
    }
    if (allFiles.some((item) => !allowed.includes(attachmentKind(item)))) {
      setAttachmentNotice("This destination does not accept every selected attachment type.");
      return;
    }
    if (
      allFiles.some((item) => item.size <= 0) ||
      allFiles.reduce((total, item) => total + item.size, 0) > ATTACHMENT_LIMIT
    ) {
      setAttachmentNotice("Attachments must total 32 MB or less.");
      return;
    }
    if (!rememberComposerFiles(selectedLane, lane.revision, allFiles)) return;
    setAttachmentNotice("");
    const next = [
      ...existing,
      ...files.map((file) => {
        const preview = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
        if (preview) objectUrlsRef.current.add(preview);
        return { file, preview };
      }),
    ];
    setUploads((all) => ({
      ...all,
      [selectedLane]: next,
    }));
  };

  const selectFile = (event: ChangeEvent<HTMLInputElement>) => {
    addFiles(Array.from(event.currentTarget.files ?? []));
    event.currentTarget.value = "";
  };
  const releasePreview = (url?: string) => {
    if (!url) return;
    URL.revokeObjectURL(url);
    objectUrlsRef.current.delete(url);
  };
  const clearUpload = (index: number) => {
    const current = uploads[selectedLane] ?? [];
    const next = current.filter((_, position) => position !== index);
    if (!rememberComposerFiles(selectedLane, lane?.revision, next.map(item => item.file))) return;
    releasePreview(current[index]?.preview);
    setAttachmentNotice("");
    setUploads((all) => ({ ...all, [selectedLane]: next }));
  };

  const cancelQueued = (turn: ChatTurn) => {
    if (dispatching.current.has(turn.id)) return;
    queuedFiles.current.delete(turn.id);
    outgoingImages.current.get(turn.id)?.forEach(releasePreview);
    outgoingImages.current.delete(turn.id);
    commitTurns((current) => withoutTurn(current, turn.lane, turn.id));
  };
  const localFileCount = (turn: ChatTurn) =>
    queuedFiles.current.get(turn.id)?.length ?? 0;
  // A queued turn, or one the local guard stopped, that needs (or just got)
  // replacement files. Relay-side outcomes are never offered a retry here.
  const needsRecovery = (turn: ChatTurn) =>
    turnNeedsRecovery(
      turn,
      localFileCount(turn),
      reattached[turn.id] === true,
      dispatching.current.has(turn.id),
    );
  const reattachFiles = async (turn: ChatTurn, files: File[]) => {
    // Bind to the turn's own lane and ID, whatever lane is selected now.
    const current = turnsRef.current[turn.lane]?.find((item) => item.id === turn.id);
    if (!current || !isRecoverable(current, dispatching.current.has(turn.id)) || !files.length) return;
    const expected = originalIdentities(current.attachmentIdentities, requiredFileCount(current));
    if (!expected) {
      setRecoveryNotices(all => ({ ...all, [current.id]: ORIGINAL_IDENTITY_MISSING }));
      return;
    }
    const destination = lanesRef.current.find((item) => item.id === current.lane);
    const problem = relinkProblem(
      current,
      destination,
      files,
      attachmentLimit(destination),
      ATTACHMENT_LIMIT,
      (file) => attachmentKind(file as File),
    );
    if (problem) {
      setRecoveryNotices((all) => ({ ...all, [current.id]: problem }));
      return;
    }
    const attempt = Symbol();
    relinking.current.set(current.id, attempt);
    stopConfirming(current.id);
    setRecoveryNotices(all => ({ ...all, [current.id]: "Checking selected files…" }));
    let matching: Awaited<ReturnType<typeof snapshotAttachments>> | null = null;
    let verificationProblem = WRONG_ORIGINAL_FILES;
    try {
      matching = matchOriginalAttachments(expected, await snapshotAttachments(files, attachmentKind));
    } catch {
      verificationProblem = "Couldn't verify the selected files. Nothing was attached or sent.";
    }
    if (relinking.current.get(current.id) !== attempt) return;
    relinking.current.delete(current.id);
    if (!mountedRef.current || !turnsRef.current[current.lane]?.includes(current) || dispatching.current.has(current.id)) return;
    const freshDestination = lanesRef.current.find(item => item.id === current.lane);
    const freshProblem = relinkProblem(current, freshDestination, files, attachmentLimit(freshDestination), ATTACHMENT_LIMIT, file => attachmentKind(file as File));
    if (!matching || freshProblem) {
      setRecoveryNotices(all => ({ ...all, [current.id]: freshProblem || verificationProblem }));
      return;
    }
    const verified = matching.map(item => item.file);
    queuedFiles.current.set(current.id, verified);
    outgoingImages.current.get(current.id)?.forEach(releasePreview);
    const previews = verified.map((file) => {
      if (!file.type.startsWith("image/")) return undefined;
      const url = URL.createObjectURL(file);
      objectUrlsRef.current.add(url);
      return url;
    });
    if (previews.some(Boolean)) outgoingImages.current.set(current.id, previews);
    else outgoingImages.current.delete(current.id);
    setRecoveryNotices((all) => ({ ...all, [current.id]: "" }));
    setReattached((all) => ({ ...all, [current.id]: true }));
    // Text, original file names and order, lane, revision and reply stay as queued.
    // Choosing matching bytes does not send anything.
  };
  // Put a stranded message back in its own lane's composer, bound to the
  // revision it was queued for. A newer draft there is never overwritten, and
  // the message is removed only after the composer is durably saved.
  const restoreStranded = (turn: ChatTurn) => {
    const current = turnsRef.current[turn.lane]?.find((item) => item.id === turn.id);
    if (!current || !isRecoverable(current, dispatching.current.has(current.id))) return;
    const destination = lanes.find((item) => item.id === current.lane);
    const blocked = restoreBlock(current, destination, {
      text: drafts[current.lane]?.text ?? "",
      uploads: uploads[current.lane]?.length ?? 0,
      quote: quotes[current.lane] ?? null,
    });
    if (blocked) {
      setRecoveryNotices((all) => ({ ...all, [current.id]: blocked }));
      return;
    }
    const quote = restoredQuote(current);
    const nextDrafts = {
      ...drafts,
      [current.lane]: {
        text: current.text,
        replyTo: quote,
        revision: current.revision,
        requiredAttachments: current.attachmentNames ?? (current.attachmentName ? [current.attachmentName] : []),
        requiredAttachmentIdentities: current.attachmentIdentities,
      },
    };
    const nextQuotes = { ...quotes, [current.lane]: quote };
    if (!saveComposer({ drafts: nextDrafts, quotes: nextQuotes })) {
      setRecoveryNotices((all) => ({
        ...all,
        [current.id]: "Couldn’t save the composer. The message stays here.",
      }));
      return;
    }
    const files = localFileCount(current) === requiredFileCount(current)
      ? queuedFiles.current.get(current.id) ?? []
      : [];
    setDrafts(nextDrafts);
    setQuotes(nextQuotes);
    if (files.length)
      setUploads((all) => ({
        ...all,
        [current.lane]: files.map((file) => {
          const preview = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
          if (preview) objectUrlsRef.current.add(preview);
          return { file, preview };
        }),
      }));
    removeStranded(current);
    window.setTimeout(
      () =>
        document
          .querySelector<HTMLTextAreaElement>(".chat-composer__input")
          ?.focus(),
      0,
    );
  };
  const removeStranded = (turn: ChatTurn) => {
    relinking.current.delete(turn.id);
    cancelQueued(turn);
    stopConfirming(turn.id);
    setReattached(({ [turn.id]: _, ...rest }) => rest);
    setRecoveryNotices(({ [turn.id]: _, ...rest }) => rest);
  };
  const stopConfirming = (id: string) =>
    setConfirmingRetry(({ [id]: _, ...rest }) => rest);
  const askToRetry = (turn: ChatTurn) => {
    const current = turnsRef.current[turn.lane]?.find((item) => item.id === turn.id);
    if (!current || dispatching.current.has(current.id) || relinking.current.has(current.id)) return;
    const destination = lanesRef.current.find((item) => item.id === current.lane);
    const blocked = retryBlock(current, destination, localFileCount(current));
    if (blocked) {
      setRecoveryNotices((all) => ({ ...all, [current.id]: blocked }));
      return;
    }
    setRecoveryNotices((all) => ({ ...all, [current.id]: "" }));
    setConfirmingRetry((all) => ({ ...all, [current.id]: current.revision ?? "" }));
    window.setTimeout(
      () =>
        document
          .querySelector<HTMLButtonElement>(
            '[data-recovery-turn="' + current.id + '"] .chat-recovery__keep',
          )
          ?.focus(),
      0,
    );
  };
  const retryStranded = (turn: ChatTurn) => {
    const current = turnsRef.current[turn.lane]?.find((item) => item.id === turn.id);
    const bound = confirmingRetry[turn.id];
    stopConfirming(turn.id);
    if (!current || bound === undefined || dispatching.current.has(current.id) || relinking.current.has(current.id)) return;
    const destination = lanesRef.current.find((item) => item.id === current.lane);
    const blocked = (current.revision ?? "") !== bound
      ? "The destination changed after this message was queued. Nothing was sent."
      : retryBlock(current, destination, localFileCount(current));
    if (blocked) {
      setRecoveryNotices((all) => ({ ...all, [current.id]: blocked }));
      return;
    }
    setReattached(({ [current.id]: _, ...rest }) => rest);
    setRecoveryNotices(({ [current.id]: _, ...rest }) => rest);
    void dispatch(current, true);
  };
  const dispatch = async (turn: ChatTurn, previouslyQueued = false) => {
    const { id, lane: laneId, text } = turn;
    if (dispatching.current.has(id)) return;
    const destination = lanesRef.current.find((item) => item.id === laneId);
    if (previouslyQueued && requiredFileCount(turn) && destinationChanged(turn, destination)) {
      setSendError("The destination changed or could not be verified. Nothing was sent.");
      return;
    }
    if (
      turn.replyTo &&
      (!destination ||
        destination.threaded_replies !== true ||
        turn.replyTo.lane !== laneId ||
        turn.replyRevision !== destination.revision)
    ) {
      updateTurn(laneId, id, {
        state: "not_sent",
        error: "The selected native reply target is unavailable. Nothing was sent.",
      });
      return;
    }
    const files = queuedFiles.current.get(id) ?? [];
    const requiredFiles = turn.attachmentNames?.length ??
      (turn.attachmentName ? 1 : 0);
    if (requiredFiles && files.length !== requiredFiles) {
      updateTurn(laneId, id, {
        state: "not_sent",
        error: REATTACH_ERROR,
      });
      return;
    }
    if (files.length > attachmentLimit(destination)) {
      updateTurn(laneId, id, {
        state: "not_sent",
        error: "The destination no longer accepts this attachment batch. Nothing was sent.",
      });
      return;
    }
    // Save the exact ID and recipient before the adapter can see any bytes.
    const snapshot = turnsRef.current;
    const reserved = {
      ...snapshot,
      [laneId]: (snapshot[laneId] ?? []).map((t) =>
        t.id === id ? { ...t, state: "sending" as const, attachmentIdentities: undefined } : t,
      ),
    };
    if (!reserved[laneId].some((t) => t.id === id) || !saveTurns(reserved)) {
      setSendError("Couldn’t save the message ID. Nothing was sent.");
      return;
    }
    turnsRef.current = reserved;
    setTurns(reserved);
    dispatching.current.add(id);
    let submitted = false;
    let attachmentCount = 0;
    try {
      const attachments = await Promise.all(
        files.map(async (file) => ({
          kind: attachmentKind(file),
          name: file.name,
          data: await fileAsBase64(file),
        })),
      );
      attachmentCount = attachments.length;
      if (previouslyQueued && attachmentCount && destinationChanged(turn, lanesRef.current.find(item => item.id === laneId))) {
        throw Error("The destination changed or could not be verified. Nothing was sent.");
      }
      submitted = true;
      const result = await chat<TurnResponse>({
        op: "send",
        revision: turn.revision,
        lane: laneId,
        id,
        text,
        ...(turn.replyTo
          ? {
              reply_to: {
                lane: turn.replyTo.lane,
                kind: turn.replyTo.kind,
                id: turn.replyTo.id,
              },
            }
          : {}),
        ...(attachments.length === 1
          ? { attachment: attachments[0] }
          : attachments.length > 1
            ? { attachments }
            : {}),
      });
      if (
        result.id !== id ||
        result.text !== text ||
        (result.lane && result.lane !== laneId)
      )
        throw Error("Receipt mismatch");
      applyReceipt(laneId, id, result);
    } catch (error) {
      const failure = error as DeliveryError & { status?: number };
      updateTurn(laneId, id, {
        state: failedDeliveryState(submitted, failure),
        error:
          turn.replyTo && failure.status === 422
            ? "This destination cannot send native threaded replies. The message was not sent."
            : attachmentCount > 1 && failure.status === 422
              ? "This destination did not accept the attachment batch. Nothing was sent."
              : failure.message,
      });
    } finally {
      queuedFiles.current.delete(id);
      dispatching.current.delete(id);
    }
  };
  const send = async () => {
    if (!lane || !canCompose || preparingSend.current) return;
    if (!lane.attachments && hasUpload) {
      setAttachmentNotice("Attachments are unavailable for this destination.");
      return;
    }
    if (uploadLimitError) {
      setAttachmentNotice(uploadLimitError);
      return;
    }
    if (replyLimitError) {
      setSendError(replyLimitError);
      return;
    }
    if (missingFilesError) {
      setSendError("Nothing was sent. " + missingFilesError);
      return;
    }
    const pinned = drafts[lane.id]?.revision ?? drafts[lane.id]?.liveAttachmentSelection?.revision;
    if ((requiredNames?.length && !pinned?.trim()) || (pinned && pinned !== lane.revision)) {
      setSendError(
        "The destination changed after this draft was restored. Nothing was sent. Copy the text and clear the composer to send it to the current destination.",
      );
      return;
    }
    const initial = composerRef.current;
    let snapshots: Awaited<ReturnType<typeof snapshotAttachments>> = [];
    if (hasUpload) {
      preparingSend.current = true;
      try {
        snapshots = await snapshotAttachments(laneUploads.map(item => item.file), attachmentKind);
      } catch {
        if (mountedRef.current) setSendError("Couldn’t verify the selected files. Nothing was sent.");
        return;
      } finally {
        preparingSend.current = false;
      }
    }
    const live = composerRef.current;
    const currentLane = lanesRef.current.find(item => item.id === lane.id);
    if (!mountedRef.current || live.selectedLane !== initial.selectedLane) return;
    const liveDraft = live.drafts[lane.id];
    const initialDraft = initial.drafts[lane.id];
    if (!currentLane || currentLane.revision !== lane.revision || liveDraft?.text !== initialDraft?.text ||
        liveDraft?.requiredAttachments !== initialDraft?.requiredAttachments || liveDraft?.revision !== initialDraft?.revision ||
        live.quotes[lane.id] !== initial.quotes[lane.id] || live.uploads[lane.id] !== initial.uploads[lane.id]) {
      setSendError("The draft or destination changed while checking the files. Nothing was sent.");
      return;
    }
    if (snapshots.length && (snapshots.length > attachmentLimit(currentLane) || !currentLane.attachments ||
        snapshots.some(item => !(currentLane.attachment_kinds ?? ["image", "video", "file"]).includes(item.identity.kind)))) {
      setSendError("The destination no longer accepts these files. Nothing was sent.");
      return;
    }
    if (requiredNames?.length) {
      const expected = originalIdentities(initial.drafts[lane.id]?.requiredAttachmentIdentities, requiredNames.length);
      const ordered = expected && matchOriginalAttachments(expected, snapshots);
      if (!ordered) {
        setSendError(expected ? WRONG_ORIGINAL_FILES : ORIGINAL_IDENTITY_MISSING);
        return;
      }
      snapshots = ordered;
    }
    const turn: ChatTurn = {
      id: newId(),
      lane: lane.id,
      text: messageText,
      state: "queued",
      revision: lane.revision,
      createdAt: Date.now(),
      attachmentName: snapshots[0]?.file.name,
      attachmentNames: snapshots.map(item => item.file.name),
      attachmentIdentities: snapshots.length ? snapshots.map(item => item.identity) : undefined,
      replyTo: quote
        ? { lane: quote.lane, kind: quote.kind, id: quote.id }
        : undefined,
      replyRevision: quote?.revision,
      replyText: quote?.text,
    };
    // Mark the persisted draft before recording its turn or contacting the
    // relay. On reload only the matching durable turn consumes this draft.
    if (!saveComposer({
      drafts: { ...live.drafts, [lane.id]: { ...live.drafts[lane.id], text, sendingTurnId: turn.id } },
      quotes: live.quotes,
    })) {
      setComposerSaveFailed(true);
      setSendError("Couldn’t save the draft. Nothing was sent.");
      return;
    }
    if (hasUpload) queuedFiles.current.set(turn.id, snapshots.map(item => item.file));
    const queued = {
      ...turnsRef.current,
      [lane.id]: [...(turnsRef.current[lane.id] ?? []), turn],
    };
    if (!saveTurns(queued)) {
      queuedFiles.current.delete(turn.id);
      setSendError("Couldn’t save the draft. Nothing was sent.");
      return;
    }
    const previewUrls = snapshots.map(({ source }) => laneUploads.find(item => item.file === source)?.preview);
    if (previewUrls.some(Boolean)) outgoingImages.current.set(turn.id, previewUrls);
    turnsRef.current = queued;
    setTurns(queued);
    cancelDraft(true);
    if (currentLane.online) void dispatch(turn, Boolean(requiredNames?.length));
    requestAnimationFrame(() =>
      scrollRef.current?.scrollToEnd({ animated: true }),
    );
  };

  const cancelDraft = (keepPreviews = false) => {
    if (!keepPreviews) laneUploads.forEach((item) => releasePreview(item.preview));
    setAttachmentNotice("");
    setDrafts((all) => ({
      ...all,
      [selectedLane]: { text: "", replyTo: null },
    }));
    setQuotes((all) => ({ ...all, [selectedLane]: null }));
    setUploads((all) => ({ ...all, [selectedLane]: [] }));
    setSendError("");
  };

  const quoteReply = (turn: ChatTurn, kind: "reply_id" | "message_id") => {
    if (lane?.threaded_replies !== true) return;
    const id = kind === "reply_id" ? turn.replyId : turn.messageId;
    const quoted = kind === "reply_id" ? turn.reply : turn.text;
    if (!id || !quoted || turn.lane !== selectedLane) return;
    setQuotes((all) => ({
      ...all,
      [selectedLane]: {
        lane: turn.lane,
        kind,
        id,
        text: quoted.trim().slice(0, 700),
        revision: lane.revision,
      },
    }));
    window.setTimeout(
      () =>
        document
          .querySelector<HTMLTextAreaElement>(".chat-composer__input")
          ?.focus(),
      0,
    );
  };

  const renderOutgoingAttachments = (turn: ChatTurn) => {
    const names = turn.attachmentNames ?? (turn.attachmentName ? [turn.attachmentName] : []);
    if (!names.length) return null;
    const batch = outgoingImages.current.get(turn.id);
    const gallery = names.length > 1 && batch?.every(Boolean);
    return (
      <div className={gallery ? "chat-attachment-gallery" : "chat-attachment-stack"}>
        {names.map((name, index) => {
          const url = batch?.[index];
          return url ? <ImagePreview key={index} url={url} name={name} /> : (
            <View key={index} className="chat-message__attachment">
              <Paperclip size={15} />
              <Text>{name}</Text>
            </View>
          );
        })}
      </div>
    );
  };

  const renderRecovery = (turn: ChatTurn) => {
    const destination = lanes.find((item) => item.id === turn.lane);
    const count = requiredFileCount(turn);
    const present = localFileCount(turn) === count;
    const blocked = retryBlock(turn, destination, localFileCount(turn));
    const changed = !destination || destination.revision !== turn.revision;
    const status = !present
      ? (count === 1 ? "The attached file is" : "The attached files are") +
        " no longer on this computer. Reattach to send this message."
      : changed
        ? "The destination changed after this message was queued. Nothing will be sent to it."
        : blocked
          ? "Files reattached. " + blocked
          : "Files reattached. Nothing is sent until you retry.";
    const notice = recoveryNotices[turn.id];
    const confirming = confirmingRetry[turn.id] !== undefined && !blocked;
    const name = destination?.name || turn.lane;
    if (confirming)
      return (
        <div
          className="chat-delivery-note chat-delivery-note--recovery"
          data-testid="attachment-recovery"
          data-recovery-turn={turn.id}
        >
          <span className="chat-recovery__status" role="status">
            {"Send this message and its " + (count === 1 ? "file" : count + " files") + " to " + name + " now?"}
          </span>
          <button type="button" onClick={() => retryStranded(turn)}>{"Send to " + name}</button>
          <button type="button" className="chat-recovery__keep" onClick={() => stopConfirming(turn.id)}>
            Keep it here
          </button>
        </div>
      );
    return (
      <div
        className="chat-delivery-note chat-delivery-note--recovery"
        data-testid="attachment-recovery"
        data-recovery-turn={turn.id}
      >
        <span className="chat-recovery__status" aria-live="polite">{status}</span>
        {notice && <span className="chat-recovery__notice" role="status">{notice}</span>}
        <button
          type="button"
          onClick={(event) =>
            (event.currentTarget.nextElementSibling as HTMLInputElement | null)?.click()}
        >
          Reattach
        </button>
        <input
          className="chat-file-input"
          type="file"
          multiple={count > 1}
          aria-label="Choose replacement files for this message"
          onChange={(event) => {
            void reattachFiles(turn, Array.from(event.currentTarget.files ?? []));
            event.currentTarget.value = "";
          }}
        />
        <button type="button" disabled={!!blocked || relinking.current.has(turn.id)} onClick={() => askToRetry(turn)}>
          Review and send
        </button>
        <button type="button" onClick={() => restoreStranded(turn)}>Restore to composer</button>
        <button type="button" onClick={() => removeStranded(turn)}>Remove</button>
      </div>
    );
  };

  const renderLocalTurn = (turn: ChatTurn) => (
    <View key={turn.lane + ":" + turn.id} className="chat-exchange">
      <View className="chat-message chat-message--outgoing">
        {turn.replyTo && turn.replyText && (
          <div className="chat-message__quoted">
            <span>Replying to</span>
            <Text>{turn.replyText}</Text>
          </div>
        )}
        <Text className="chat-message__text"><ChatLinkText text={turn.text} /></Text>
        {renderOutgoingAttachments(turn)}
        <View className="chat-message__meta">
          <Text>{formatTime(turn.createdAt)}</Text>
          <Text className={"chat-state chat-state--" + turn.state}>
            {turn.state === "queued"
              ? "Queued"
              : turn.state === "replied"
                ? "Sent"
                : turn.state === "pending"
                  ? "Sent"
                  : turn.state === "sending"
                    ? "Sending"
                    : turn.state === "not_sent"
                      ? "Not sent"
                      : "Delivery unconfirmed"}
          </Text>
          {lane?.threaded_replies === true && turn.messageId && (
            <Pressable
              className="chat-reply"
              accessibilityLabel="Reply to sent message"
              onPress={() => quoteReply(turn, "message_id")}
            >
              <Reply size={14} />
              <Text>Reply</Text>
            </Pressable>
          )}
        </View>
      </View>
      {turn.replyTo && turn.replyText && (
        <View className="chat-delivery-note" data-testid="sent-reply-target">
          <Reply size={14} />
          <Text>Threaded reply to {turn.replyText}</Text>
        </View>
      )}
      {turn.state === "replied" && turn.reply && (
        <View className="chat-message chat-message--incoming">
          <View className="chat-message__sender">
            <View className="chat-avatar">
              {(lane?.name ?? "M").slice(0, 1).toUpperCase()}
            </View>
            <Text>{lane?.name ?? "Reply"}</Text>
          </View>
          <Text className="chat-message__text"><ChatLinkText text={turn.reply} /></Text>
          {(turn.media ?? []).map((item) => {
            const key =
              selectedLane + ":" + turn.id + ":" + item.id;
            const url = mediaUrls[key];
            const filePreview = filePreviews[key];
            const fileName =
              (typeof item.name === "string" && item.name.trim()) ||
              "Received file";
            const fileMime = filePreview?.mime ?? safeMimeType(item.mime);
            const reportedSize = item.size;
            const fileSize =
              filePreview?.size ??
              (Number.isSafeInteger(reportedSize) && (reportedSize ?? -1) >= 0
                ? reportedSize
                : undefined);
            return (
              <View key={item.id} className="chat-media">
                {url && !mediaErrors[key] && item.kind === "image" && (
                  <img
                    src={url}
                    className="chat-media__image"
                    alt={
                      item.label
                        ? item.label + " image"
                        : "Shared image"
                    }
                    onError={() => mediaFailed(key)}
                  />
                )}
                {url && !mediaErrors[key] && item.kind === "video" && (
                  <video
                    src={url}
                    className="chat-media__video"
                    controls
                    onError={() => mediaFailed(key)}
                  />
                )}
                {item.kind === "file" && (
                  <div className="chat-media__file">
                    <div
                      className="chat-media__file-metadata"
                      data-testid="chat-file-metadata"
                    >
                      <Paperclip size={16} aria-hidden="true" />
                      <span className="chat-media__file-details">
                        <strong className="chat-media__file-name">
                          {fileName}
                        </strong>
                        <span className="chat-media__file-info">
                          {fileMime}
                          {fileSize !== undefined
                            ? ` · ${formatFileSize(fileSize)}`
                            : ""}
                        </span>
                      </span>
                    </div>
                    {filePreview?.text !== null &&
                      filePreview?.text !== undefined && (
                        <pre
                          className="chat-media__file-text"
                          data-testid="chat-file-text-preview"
                          aria-label={`Text preview of ${fileName}`}
                        >
                          {filePreview.text || "(Empty text file)"}
                        </pre>
                      )}
                    {filePreview?.truncated && (
                      <Text className="chat-media__file-truncated">
                        Preview truncated
                      </Text>
                    )}
                    {!filePreview && !mediaErrors[key] && (
                      <View className="chat-media__loading">
                        <LoaderCircle size={15} />
                        <Text>Loading file preview</Text>
                      </View>
                    )}
                    {mediaErrors[key] && (
                      <div className="chat-media__failure">
                        <Text className="chat-media__error">File contents unavailable.</Text>
                        <button onClick={() => mediaRetry(key)}>Retry</button>
                      </div>
                    )}
                  </div>
                )}
                {item.kind !== "file" && mediaErrors[key] && (
                  <div className="chat-media__failure">
                    <Text className="chat-media__error">Attachment unavailable.</Text>
                    <button onClick={() => mediaRetry(key)}>Retry</button>
                  </div>
                )}
                {item.kind !== "file" && !url && !mediaErrors[key] && (
                  <View className="chat-media__loading">
                    <LoaderCircle size={15} />
                    <Text>Loading attachment</Text>
                  </View>
                )}
                {item.label && (
                  <Text className="chat-media__label">
                    {item.label}
                  </Text>
                )}
              </View>
            );
          })}
          <View className="chat-message__footer">
            <Text className="chat-message__meta-text">{formatTime(turn.createdAt)}</Text>
            {lane?.threaded_replies === true && turn.replyId && (
              <Pressable
                className="chat-reply"
                accessibilityLabel="Reply to received message"
                onPress={() => quoteReply(turn, "reply_id")}
              >
                <Reply size={14} />
                <Text>Reply</Text>
              </Pressable>
            )}
          </View>
        </View>
      )}
      {needsRecovery(turn) && renderRecovery(turn)}
      {turn.state === "queued" && !needsRecovery(turn) && (
        <div className="chat-delivery-note">
          <span>
            {lane?.online
              ? "Ready when you are"
              : "Queued for " + (lane?.name || turn.lane)}
          </span>
          {lane?.online && (
            <button onClick={() => void dispatch(turn, true)}>
              Send now
            </button>
          )}
          <button onClick={() => cancelQueued(turn)}>Cancel</button>
        </div>
      )}
      {turn.state === "uncertain" && (
        <View className="chat-delivery-note">
          <Clock3 size={14} />
          <Text>
            Delivery is uncertain. Checking this message before
            taking another action.
          </Text>
        </View>
      )}
      {turn.state === "not_sent" && !needsRecovery(turn) && (
        <View className="chat-delivery-note chat-delivery-note--error">
          <ShieldAlert size={14} />
          <Text>{turn.error || "This message was not sent."}</Text>
        </View>
      )}
    </View>
  );

  return (
    <View className="mairon-chat">
      <View className="chat-topbar">
        <View className="chat-brand">
          <Image
            source={{ uri: icon }}
            className="chat-brand__portrait"
            accessibilityLabel="Mairon"
          />
          <View>
            <Text className="chat-brand__title">Mairon</Text>
          </View>
        </View>
        <View className="chat-topbar__actions">
          <BrowserShortcuts />
          <Text className="chat-secure">
            <span className="chat-secure__dot" /> Private workspace
          </Text>
          <Pressable
            className="chat-icon-button"
            accessibilityLabel="Refresh destinations"
            onPress={() => { setAppRefresh(value => value + 1); void refreshLanes(); }}
          >
            <RefreshCw size={17} />
          </Pressable>
        </View>
      </View>
      <View className="chat-lanes" accessibilityLabel="Conversations">
        {loadingLanes && !lanes.length && (
          <View className="chat-lane-skeleton" />
        )}
        {lanes.map((item) => (
          <Pressable
            key={item.id}
            className={
              "chat-lane " +
              (selectedLane === item.id ? "chat-lane--selected" : "")
            }
            onPress={() => {
              setSelectedLane(item.id);
              setSendError("");
              setAttachmentNotice("");
            }}
            accessibilityRole="tab"
            accessibilityState={{ selected: selectedLane === item.id }}
          >
            <View className="chat-lane__label">
              <Text className="chat-lane__name">{item.name}</Text>
              <Text className="chat-lane__kind">
                {item.kind === "imessage"
                  ? "Messages"
                  : item.kind === "dot"
                    ? "Browser"
                    : "Secure chat"}
              </Text>
              {(item.account_name || item.account_email) && (
                <Text className="chat-lane__account">
                  {[item.account_name, item.account_email]
                    .filter(Boolean)
                    .join(" · ")}
                </Text>
              )}
            </View>
            <View
              className={
                "chat-presence " +
                (item.online
                  ? "chat-presence--online"
                  : "chat-presence--offline")
              }
            >
              <span />
              <Text>{item.online ? "Available" : "Offline"}</Text>
            </View>
          </Pressable>
        ))}
        {!loadingLanes && !lanes.length && (
          <View className="chat-lane-empty">
            <Text className="chat-lane-empty__title">No destinations yet</Text>
            <Text className="chat-muted">
              Set up a destination to start a conversation.
            </Text>
          </View>
        )}
      </View>
      {selectedLane === "instinct" && savedLane && <div className="app-history__switch" aria-label="Conversation view">
        <button type="button" aria-pressed={!savedSelected} onClick={() => setSavedSelected(false)}>Messages</button>
        <button type="button" aria-pressed={savedSelected} onClick={() => setSavedSelected(true)}>Mairon</button>
      </div>}
      {savedLane?.revision && <AppConversation key={savedLane.revision} revision={savedLane.revision} active={savedOpen} connected={relayReachable && savedLane.online === true} refreshKey={appRefresh} reconnect={() => void refreshLanes()} />}
      {!savedOpen && <><View className="chat-thread">
        {laneError && (
          <View className="chat-banner chat-banner--error">
            <ShieldAlert size={16} />
            <Text>{laneError}</Text>
            <Pressable
              className="chat-banner__action"
              onPress={() => void refreshLanes()}
            >
              <Text>Retry</Text>
            </Pressable>
          </View>
        )}
        {threadMode && threadStale && (
          <View className="chat-banner chat-banner--notice" role="status">
            <Text>
              {thread.syncedAt
                ? "Showing the saved conversation as of " + formatTime(thread.syncedAt) + "."
                : "The conversation could not be loaded."}
            </Text>
          </View>
        )}
        {sendError && (
          <View className="chat-banner chat-banner--notice">
            <Text>{sendError}</Text>
            <Pressable
              accessibilityLabel="Dismiss message"
              onPress={() => setSendError("")}
            >
              <X size={16} />
            </Pressable>
          </View>
        )}
        <ScrollView
          ref={scrollRef}
          className="chat-thread__scroll"
          contentContainerClassName="chat-thread__content"
        >
          {visibleTurns.length === 0 && threadItems.length === 0 ? (
            <View className="chat-welcome">
              <Image
                source={{ uri: icon }}
                className="chat-welcome__portrait"
                accessibilityLabel="Mairon"
              />
              <Text className="chat-welcome__eyebrow">
                {lane?.name ?? "Mairon"}
              </Text>
              <Text className="chat-welcome__title">
                What would you like to work on?
              </Text>
              <Text className="chat-welcome__body">
                Send a note to {lane?.name ?? "this destination"}. Your
                conversation stays in this lane.
              </Text>
              {!lane?.online && (
                <View className="chat-welcome__offline">
                  <Clock3 size={14} />
                  <Text>
                    Drafts stay here while this destination is offline.
                  </Text>
                </View>
              )}
            </View>
          ) : (
            <View className="chat-messages">
              {threadMode && thread.hasEarlier && (
                <Pressable
                  className="chat-thread__earlier"
                  data-testid="thread-load-earlier"
                  disabled={loadingEarlier}
                  onPress={() => void loadEarlier()}
                >
                  <Text>{loadingEarlier ? "Loading…" : "Load earlier messages"}</Text>
                </Pressable>
              )}
              {threadMode ? (
                <ThreadMessages
                  items={threadItems}
                  retractedGUIDs={thread.retractedGUIDs}
                  lane={THREAD_LANE}
                  laneName={lane?.name ?? "Instinct"}
                  visibleTurns={visibleTurns}
                  renderTurn={renderLocalTurn}
                />
              ) : visibleTurns.map(renderLocalTurn)}
            </View>
          )}
        </ScrollView>
      </View>
      <div
        className={"chat-composer" + (dropping ? " chat-composer--dropping" : "")}
        onDragEnter={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          dropDepth.current += 1;
          setDropping(true);
        }}
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = limit > laneUploads.length ? "copy" : "none";
        }}
        onDragLeave={() => {
          if (dropDepth.current > 0 && --dropDepth.current === 0) resetDrop();
        }}
        onDrop={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          resetDrop();
          addFiles(Array.from(event.dataTransfer.files));
        }}
      >
        {dropping && <div className="chat-composer__drop-hint" data-testid="chat-drop-hint" role="status">
          {limit > laneUploads.length ? "Drop files to attach" : "No space for more attachments"}
        </div>}
        {composerSaveFailed && (
          <Text className="chat-composer__notice" role="status">
            Draft could not be saved on this device. Copy your text before reloading.
          </Text>
        )}
        {quote && (
          <View className="chat-quote">
            <View className="chat-quote__bar" />
            <View className="chat-quote__copy">
              <Text className="chat-quote__label">Replying to</Text>
              <Text className="chat-quote__text" numberOfLines={2}>
                {quote.text}
              </Text>
            </View>
            <Pressable
              accessibilityLabel="Cancel native reply"
              data-testid="cancel-native-reply"
              className="chat-quote__close"
              onPress={() =>
                setQuotes((all) => ({ ...all, [selectedLane]: null }))
              }
            >
              <X size={15} />
            </Pressable>
          </View>
        )}
        {laneUploads.length > 0 && (
          <div className="chat-upload-panel">
            <Text className="chat-composer__notice">{laneUploads.length} of {limit} attachments</Text>
            <div className="chat-upload-list" data-testid="chat-upload-list">
            {laneUploads.map((item, index) => (
              <View className="chat-upload" key={item.file.name + ":" + index}>
                {item.preview ? (
                  <img src={item.preview} className="chat-upload__image" alt={"Preview of " + item.file.name} />
                ) : (
                  <Paperclip size={16} />
                )}
                <View className="chat-upload__details">
                  <Text className="chat-upload__name">{item.file.name}</Text>
                  <Text className="chat-upload__size">
                    {Math.max(1, Math.ceil(item.file.size / 1024))} KB
                  </Text>
                </View>
                <Pressable
                  className="chat-upload__remove"
                  accessibilityLabel={"Remove attachment " + item.file.name}
                  data-testid={"remove-upload-" + index}
                  onPress={() => clearUpload(index)}
                >
                  <X size={16} />
                </Pressable>
              </View>
            ))}
            </div>
          </div>
        )}
        {attachmentNotice && (
          <Text className="chat-composer__notice">{attachmentNotice}</Text>
        )}
        {!!requiredNames?.length && (
          <div className="chat-composer__notice chat-composer__required" role="status" data-testid="chat-required-files">
            <span>{missingFilesError || "The selected files will be checked against the originals before sending."}</span>
            <button
              type="button"
              onClick={() => {
                laneUploads.forEach(item => releasePreview(item.preview));
                setUploads(all => ({ ...all, [selectedLane]: [] }));
                setDrafts(all => ({
                  ...all,
                  [selectedLane]: { ...all[selectedLane], text: all[selectedLane]?.text ?? "", requiredAttachments: undefined, requiredAttachmentIdentities: undefined, liveAttachmentSelection: undefined },
                }));
                setSendError("");
              }}
            >
              Drop the files
            </button>
          </div>
        )}
        {attachmentCapabilityNotice && (
          <Text className="chat-composer__capability" role="status" data-testid="chat-attachment-capability">
            {attachmentCapabilityNotice}
          </Text>
        )}
        {uploadLimitError && (
          <Text className="chat-composer__notice" role="status" data-testid="chat-attachment-limit">
            {uploadLimitError}
          </Text>
        )}
        {replyLimitError && (
          <Text className="chat-composer__notice" role="status" data-testid="chat-reply-limit">
            {replyLimitError}
          </Text>
        )}
        <View
          className={
            "chat-composer__bar " +
            (!lane?.online ? "chat-composer__bar--offline" : "")
          }
        >
          <Pressable
            className="chat-composer__attach"
            accessibilityLabel="Attach a file"
            onPress={() => fileRef.current?.click()}
            disabled={
              laneUploads.length >= limit
            }
          >
            <FilePlus2 size={19} />
          </Pressable>
          <input
            ref={fileRef}
            className="chat-file-input"
            type="file"
            multiple={limit > 1}
            accept={lane?.attachment_kinds?.length
              ? lane.attachment_kinds.map((kind) =>
                  kind === "image" ? "image/*" : kind === "video" ? "video/*" : "*/*",
                ).join(",")
              : undefined}
            onChange={selectFile}
            aria-label="Choose a photo, video or file"
          />
          <TextInput
            className="chat-composer__input"
            value={text}
            onChangeText={setDraft}
            onSubmitEditing={() => void send()}
            placeholder={
              lane?.online
                ? "Message " + lane.name + "…"
                : "Draft for " + (lane?.name ?? "this lane") + " while offline…"
            }
            multiline
            maxLength={12000}
            accessibilityLabel="Write a message"
          />
          {(canCompose || quote) && (
            <Pressable
              className="chat-composer__cancel"
              accessibilityLabel="Clear unsent draft"
              onPress={() => cancelDraft()}
            >
              <X size={17} />
            </Pressable>
          )}
          <Pressable
            className={
              "chat-composer__send " +
              (canSend ? "chat-composer__send--ready" : "")
            }
            accessibilityLabel="Send message"
            disabled={!canSend}
            onPress={() => void send()}
          >
            <Send size={17} />
          </Pressable>
        </View>
        <View className="chat-composer__bottom">
          <Text className="chat-composer__hint">
            {lane?.online
              ? "Return to send · Shift + Return for a new line"
              : "Offline · send to queue here, then confirm when online"}
          </Text>
          <Text className="chat-composer__privacy">
            {lane?.kind === "imessage"
              ? "Sent through Messages"
              : "Sent to this destination"}
          </Text>
        </View>
      </div></>}
    </View>
  );
}
