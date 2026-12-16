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
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ChangeEvent } from "react";
import { chat, media } from "./api";
import { BrowserShortcuts } from "./BrowserShortcuts";
import { ChatLinkText } from "./ChatLinkText";
import { ThreadMessages } from "./ThreadMessages";
import {
  ChatReplyTarget,
  ChatMedia,
  ChatTurn,
  LaneDraft,
  ReplyQuote,
  ThreadMode,
  ThreadItem,
  ThreadState,
  clearThreadInvalidation,
  clearComposerLane,
  emptyThread,
  failedDeliveryState,
  isVerifiedPairingChange,
  loadComposer,
  loadThread,
  loadTurns,
  invalidateThreadCache,
  mergeThread,
  mergeTurn,
  parseThreadPage,
  saveComposer,
  saveThread,
  saveTurns,
  threadList,
  turnMatchesRevision,
  turnsForRevision,
  uncoveredTurns,
  withoutTurn,
} from "./chatState";
import "./chat.css";
import {AppConversation} from "./AppConversation";
import type {AttentionUpdate, ChatAttentionContext} from "./attentionRuntime.ts";
import type {Reply as AttentionReply} from "./attention.ts";
import {attentionReceiptSignature, isSufficientlyVisible, readIntersectionThresholds} from "./attentionVisibility.ts";

type Lane = {
  revision?: string;
  id: string;
  name: string;
  kind: string;
  online: boolean;
  attachments?: boolean;
  multiple_attachments?: boolean;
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
  revision?: string;
};
type AttachmentInput = { kind: string; name: string; data: string };
type DeliveryError = Error & { notSent?: boolean };
type Upload = { file: File; preview?: string };
type FilePreview = { mime: string; size: number; text: string | null; truncated: boolean };
type AttentionCallbacks = {
  active?: boolean;
  attentionRoute?: string;
  onAttentionContext?: (context: ChatAttentionContext) => void;
  onAttentionReplies?: (update: AttentionUpdate) => void;
  onAttentionRouteConsumed?: () => void;
};
const validLaneRevision = (value: unknown): value is string =>
  typeof value === "string" && /^[0-9a-f]{64}$/i.test(value);
const attentionRouteFor = (lane: Lane) => lane.revision!;

function threadItemKey(item: ThreadItem): string {
  return item.turn && !item.turn.answers ? "t:" + item.turn.id : "g:" + item.guid;
}

const ATTACHMENT_LIMIT = 32 * 1024 * 1024;
const ATTACHMENT_COUNT_LIMIT = 10;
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

type ThreadAnchor = { guid: string; offset: number };

function captureThreadAnchors(node: HTMLDivElement): ThreadAnchor[] {
  const top = node.getBoundingClientRect().top;
  const bottom = top + node.clientHeight;
  return [...node.querySelectorAll<HTMLElement>('[data-testid="thread-item"][data-guid]')]
    .map((row) => ({ row, rect: row.getBoundingClientRect() }))
    .filter(({ rect }) => rect.bottom > top && rect.top < bottom)
    .map(({ row, rect }) => ({ guid: row.dataset.guid!, offset: rect.top - top }));
}

function restoreThreadAnchor(node: HTMLDivElement, anchors: ThreadAnchor[]): boolean {
  const top = node.getBoundingClientRect().top;
  for (const anchor of anchors) {
    const row = node.querySelector<HTMLElement>(`[data-guid="${CSS.escape(anchor.guid)}"]`);
    if (!row) continue;
    const offset = row.getBoundingClientRect().top - top;
    if (Math.abs(offset - anchor.offset) > 0.5) node.scrollTop += offset - anchor.offset;
    return true;
  }
  return false;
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

type ScrollHandle = {
  scrollToEnd: (options?: { animated?: boolean }) => void;
  getNode: () => HTMLDivElement | null;
};
const ScrollView = forwardRef<
  ScrollHandle,
  Children & { contentContainerClassName?: string; onScroll?: React.UIEventHandler<HTMLDivElement>; onUserScrollIntent?: () => void; onScrollPointerDown?: (event: React.PointerEvent<HTMLDivElement>) => void; onScrollPointerUp?: () => void }
>(({ children, className, contentContainerClassName, onScroll, onUserScrollIntent, onScrollPointerDown, onScrollPointerUp }, ref) => {
  const node = useRef<HTMLDivElement>(null);
  useImperativeHandle(ref, () => ({
    getNode: () => node.current,
    scrollToEnd: (options) =>
      node.current?.scrollTo({
        top: node.current.scrollHeight,
        behavior: options?.animated ? "smooth" : "auto",
      }),
  }));
  return (
    <div
      ref={node}
      className={className}
      onScroll={onScroll}
      onWheel={() => onUserScrollIntent?.()}
      onPointerDown={onScrollPointerDown}
      onPointerUp={onScrollPointerUp}
      onPointerCancel={onScrollPointerUp}
      onKeyDown={(event) => {
        if (["ArrowUp", "PageUp", "Home", " "].includes(event.key)) onUserScrollIntent?.();
      }}
      tabIndex={-1}
    >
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

export default function Chat({ icon, active = true, attentionRoute = "", onAttentionContext,
  onAttentionReplies, onAttentionRouteConsumed }: {icon: string} & AttentionCallbacks) {
  const [lanes, setLanes] = useState<Lane[]>([]);
  const lanesRef = useRef(lanes);
  const [selectedLane, setSelectedLane] = useState("instinct");
  const [savedSelected, setSavedSelected] = useState(false);
  const [appRefresh, setAppRefresh] = useState(0);
  const [relayReachable, setRelayReachable] = useState(false);
  const laneRead = useRef(0);
  const threadSupportRetryPending = useRef(false);
  const [turns, setTurns] = useState<Record<string, ChatTurn[]>>(() =>
    loadTurns(),
  );
  const [drafts, setDrafts] = useState<Record<string, LaneDraft>>(
    () => loadComposer(turns).drafts,
  );
  const [quotes, setQuotes] = useState<Record<string, ReplyQuote | null>>(
    () => loadComposer(turns).quotes,
  );
  const draftsRef = useRef(drafts);
  const quotesRef = useRef(quotes);
  const [uploads, setUploads] = useState<Record<string, Upload[]>>({});
  const uploadsRef = useRef(uploads);
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [filePreviews, setFilePreviews] = useState<Record<string, FilePreview>>({});
  const [mediaErrors, setMediaErrors] = useState<Record<string, boolean>>({});
  const [loadingLanes, setLoadingLanes] = useState(true);
  const [laneError, setLaneError] = useState("");
  const [sendError, setSendError] = useState("");
  const [composerSaveFailed, setComposerSaveFailed] = useState(false);
  const [attachmentNotice, setAttachmentNotice] = useState("");
  const [thread, setThread] = useState<ThreadState>(() => loadThread());
  const [threadVerified, setThreadVerified] = useState(false);
  const [threadSupported, setThreadSupported] = useState(true);
  const [threadStale, setThreadStale] = useState(false);
  const [threadRetry, setThreadRetry] = useState(0);
  const [threadRecovery, setThreadRecovery] = useState<"none" | "required" | "blocked">("none");
  const [threadRecoveryWake, setThreadRecoveryWake] = useState(0);
  const historicalThreadGUIDs = useRef(new Set<string>());
  const attentionContextCallback = useRef(onAttentionContext);
  const attentionRepliesCallback = useRef(onAttentionReplies);
  const attentionRouteConsumed = useRef(onAttentionRouteConsumed);
  const attentionReadReceipts = useRef(new Set<string>());
  const pendingReceiptAttention = useRef<Array<{scope: string; reply: AttentionReply; suppressAlerts: boolean}>>([]);
  const [documentVisible, setDocumentVisible] = useState(() => document.visibilityState === "visible");
  const attentionActiveRef = useRef(active && documentVisible);
  attentionActiveRef.current = active && documentVisible;
  useEffect(() => {
    const syncVisibility = () => setDocumentVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", syncVisibility);
    return () => document.removeEventListener("visibilitychange", syncVisibility);
  }, []);
  useEffect(() => { attentionContextCallback.current = onAttentionContext; }, [onAttentionContext]);
  useEffect(() => { attentionRepliesCallback.current = onAttentionReplies; }, [onAttentionReplies]);
  useEffect(() => { attentionRouteConsumed.current = onAttentionRouteConsumed; }, [onAttentionRouteConsumed]);
  const markVisibleAttentionReplies = useCallback((scope: string, replies: AttentionReply[]) => {
    attentionRepliesCallback.current?.({scope, replies});
  }, []);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const loadingEarlierRef = useRef(false);
  const [earlierError, setEarlierError] = useState(false);
  const [latestError, setLatestError] = useState(false);
  const [loadingLatest, setLoadingLatest] = useState(false);
  const [threadReading, setThreadReading] = useState(false);
  const [unseenThreadItems, setUnseenThreadItems] = useState(0);
  const [threadAnnouncement, setThreadAnnouncement] = useState("");
  const threadRef = useRef(thread);
  const threadGenerationRef = useRef(0);
  const threadRecoveryRef = useRef<"none" | "required" | "blocked">("none");
  const recoveryEpochRef = useRef<string | null>(null);
  const forwardRequestRef = useRef<AbortController | null>(null);
  const earlierRequestRef = useRef<AbortController | null>(null);
  const followingThreadRef = useRef(true);
  const pointerScrollingRef = useRef(false);
  const unseenThreadItemsRef = useRef(0);
  const threadIntentRef = useRef(0);
  const jumpRequestRef = useRef<AbortController | null>(null);
  const recoveryRequestRef = useRef<AbortController | null>(null);
  const jumpLockRef = useRef<{ promise: Promise<void>; finish: () => void } | null>(null);
  const pendingAnchorRef = useRef<ThreadAnchor[] | null>(null);
  const pendingLatestScrollRef = useRef(false);
  const pendingJumpFocusRef = useRef(false);
  const readingAnchorRef = useRef<ThreadAnchor[]>([]);
  const earlierButtonRef = useRef<HTMLButtonElement>(null);
  const jumpButtonRef = useRef<HTMLButtonElement>(null);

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
  const revision = lane?.revision;
  const legacyThreadScope = useRef("legacy-instinct:" + newId()).current;
  const threadScope = revision ?? legacyThreadScope;
  const attentionLanes = useMemo(
    () => lanes.filter((item): item is Lane & {revision: string} => validLaneRevision(item.revision)),
    [lanes],
  );
  const attentionRoutes = useMemo(() => [...new Set(attentionLanes.map(attentionRouteFor))].sort(), [attentionLanes]);
  const attentionScope = attentionRoutes.length ? JSON.stringify(attentionRoutes) : "";
  const attentionAvailable = relayReachable && !loadingLanes;

  const invalidateJump = useCallback(() => {
    threadIntentRef.current += 1;
    jumpRequestRef.current?.abort();
    jumpRequestRef.current = null;
    setLoadingLatest(false);
  }, []);
  const invalidateThreadReads = useCallback(() => {
    threadGenerationRef.current += 1;
    invalidateJump();
    forwardRequestRef.current?.abort();
    earlierRequestRef.current?.abort();
    recoveryRequestRef.current?.abort();
    forwardRequestRef.current = null;
    earlierRequestRef.current = null;
    recoveryRequestRef.current = null;
    jumpLockRef.current?.finish();
    jumpLockRef.current = null;
    pendingAnchorRef.current = null;
    setLoadingEarlier(false);
  }, [invalidateJump]);
  const setThreadRecoveryState = useCallback((value: "none" | "required" | "blocked") => {
    threadRecoveryRef.current = value;
    setThreadRecovery(value);
  }, []);

  const beginThreadRecovery = useCallback((epoch: string | null, preserveTombstones = true, wakePoller = false, clearPairingComposer = false) => {
    const retired = new Set(preserveTombstones ? [
      ...(threadRef.current.retractedGUIDs ?? []),
      ...Object.values(threadRef.current.items).filter((item) => item.retracted).map((item) => item.guid),
    ] : []);
    threadGenerationRef.current += 1;
    threadIntentRef.current += 1;
    earlierRequestRef.current?.abort();
    earlierRequestRef.current = null;
    loadingEarlierRef.current = false;
    pendingAnchorRef.current = null;
    const cleared: ThreadState = {
      ...emptyThread(),
      invalidated: true,
      scope: threadScope,
      epoch,
      retractedGUIDs: [...retired],
    };
    const composer = clearPairingComposer
      ? clearComposerLane({ drafts: draftsRef.current, quotes: quotesRef.current }, THREAD_LANE)
      : { drafts: { ...draftsRef.current }, quotes: { ...quotesRef.current } };
    const instinctDraft = composer.drafts[THREAD_LANE];
    if (!clearPairingComposer && instinctDraft?.replyTo) {
      composer.drafts[THREAD_LANE] = { ...instinctDraft, replyTo: { ...instinctDraft.replyTo, text: "Earlier message" } };
    }
    const instinctQuote = composer.quotes[THREAD_LANE];
    if (!clearPairingComposer && instinctQuote) composer.quotes[THREAD_LANE] = { ...instinctQuote, text: "Earlier message" };
    draftsRef.current = composer.drafts;
    quotesRef.current = composer.quotes;
    setDrafts(composer.drafts);
    setQuotes(composer.quotes);
    saveComposer(composer);
    if (clearPairingComposer) {
      for (const upload of uploadsRef.current[THREAD_LANE] ?? []) if (upload.preview) URL.revokeObjectURL(upload.preview);
      setUploads((current) => ({ ...current, [THREAD_LANE]: [] }));
    }
    commitTurns((current) => {
      const existing = current[THREAD_LANE];
      if (!existing?.length) return current;
      return {
        ...current,
        [THREAD_LANE]: existing.map((turn) => ({ ...turn, reply: null, media: [], replyText: undefined })),
      };
    });
    invalidateThreadCache(cleared);
    threadRef.current = cleared;
    setThread(cleared);
    saveThread(cleared);
    setThreadVerified(false);
    setThreadStale(true);
    setLoadingEarlier(false);
    setEarlierError(false);
    setLoadingLatest(false);
    followingThreadRef.current = true;
    readingAnchorRef.current = [];
    unseenThreadItemsRef.current = 0;
    setThreadReading(false);
    setUnseenThreadItems(0);
    recoveryEpochRef.current = epoch;
    setThreadRecoveryState("required");
    if (wakePoller) setThreadRecoveryWake((value) => value + 1);
  }, [commitTurns, setThreadRecoveryState, setThreadRecoveryWake, threadScope]);
  const enterThreadReading = useCallback(() => {
    invalidateJump();
    if (!followingThreadRef.current) return;
    followingThreadRef.current = false;
    setThreadReading(true);
    setThreadAnnouncement("Reading earlier messages.");
  }, [invalidateJump]);
  const onThreadScroll = useCallback(() => {
    const node = scrollRef.current?.getNode();
    if (!node || !threadVerified) return;
    const atBottom = node.scrollHeight - node.scrollTop - node.clientHeight <= 24;
    if (atBottom && !followingThreadRef.current) {
      followingThreadRef.current = true;
      readingAnchorRef.current = [];
      setThreadReading(false);
      unseenThreadItemsRef.current = 0;
      setUnseenThreadItems(0);
      setThreadAnnouncement("Showing the latest messages.");
    } else if (!atBottom && followingThreadRef.current && pointerScrollingRef.current) {
      enterThreadReading();
      readingAnchorRef.current = captureThreadAnchors(node);
    } else if (!atBottom) {
      readingAnchorRef.current = captureThreadAnchors(node);
    }
  }, [enterThreadReading, threadVerified]);
  const onThreadScrollIntent = useCallback(() => {
    if (jumpRequestRef.current) invalidateJump();
    if (followingThreadRef.current) enterThreadReading();
  }, [enterThreadReading, invalidateJump]);
  const onThreadPointerDown = useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    const node = scrollRef.current?.getNode();
    if (node && event.button === 0 && event.target === node) {
      pointerScrollingRef.current = true;
      if (jumpRequestRef.current) invalidateJump();
    }
  }, [invalidateJump]);
  const onThreadPointerUp = useCallback(() => { pointerScrollingRef.current = false; }, []);

  const savedLane = lanes.find(item => item.id === "instinct" && item.app_history === true && item.revision);
  const savedOpen = !!savedLane && selectedLane === "instinct" && savedSelected;
  const laneTurns = turns[selectedLane] ?? [];
  const receiptObserverVersion = attentionReceiptSignature(laneTurns);
  const threadMode = selectedLane === THREAD_LANE && threadSupported;
  const pairingChangePending = threadMode && isVerifiedPairingChange(thread.scope, revision);
  const threadItems = useMemo(
    () => (threadMode && threadVerified ? threadList(thread) : []),
    [thread, threadMode, threadVerified],
  );
  const attentionThreadItems = useMemo(() => threadList(thread), [thread]);
  const scopedLaneTurns = threadMode ? turnsForRevision(laneTurns, revision) : laneTurns;
  const visibleTurns = threadMode
    ? uncoveredTurns(scopedLaneTurns, thread)
        .filter((turn) => threadVerified || turn.state !== "replied")
        .map((turn) => threadVerified ? turn : { ...turn, reply: null, media: [], replyText: undefined })
    : laneTurns;
  const lastReply = laneTurns.at(-1)?.reply;
  const lastThreadGuid = threadItems.at(-1)?.guid;
  useEffect(() => {
    if (!active || !documentVisible || !followingThreadRef.current) return;
    scrollRef.current?.scrollToEnd({ animated: false });
  }, [active, documentVisible, selectedLane, lastReply, laneTurns.length, lastThreadGuid, threadVerified]);
  useEffect(() => {
    if (!threadMode) return;
    const node = scrollRef.current?.getNode();
    const content = node?.firstElementChild;
    if (!node || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (followingThreadRef.current) scrollRef.current?.scrollToEnd({ animated: false });
      else restoreThreadAnchor(node, readingAnchorRef.current);
    });
    observer.observe(node);
    observer.observe(content);
    return () => observer.disconnect();
  }, [threadMode]);
  const text = pairingChangePending ? "" : drafts[selectedLane]?.text ?? "";
  const quote = pairingChangePending ? null : quotes[selectedLane] ?? null;
  const laneUploads = uploads[selectedLane] ?? [];
  const hasUpload = laneUploads.length > 0;
  const messageText = text.trim();
  const uploadKinds = lane?.attachment_kinds ??
    (lane?.attachments ? ["image", "video", "file"] : []);
  const uploadLimitError = laneUploads.some(
    (item) => !uploadKinds.includes(attachmentKind(item.file)),
  )
    ? "This destination does not accept every selected attachment type."
    : laneUploads.length > 1 && lane?.multiple_attachments !== true
      ? "This destination supports one attachment per message."
      : null;
  const attachmentCapabilityNotice = !lane
    ? ""
    : !lane.attachments
      ? "Attachments are unavailable for this destination."
      : [
          lane.multiple_attachments === true ? "" : "One attachment per message.",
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
  const canSend =
    canCompose && !uploadLimitError && !replyLimitError && Boolean(lane) && !pairingChangePending;
  const queuedFiles = useRef(new Map<string, File[]>());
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
  useEffect(() => { draftsRef.current = drafts; }, [drafts]);
  useEffect(() => { quotesRef.current = quotes; }, [quotes]);
  useEffect(() => { uploadsRef.current = uploads; }, [uploads]);

  const applyThread = useCallback((page: unknown, mode: ThreadMode, replace = false, scrubOnlyStale = false) => {
    const parsed = parseThreadPage(page, mode);
    if (parsed.reset) {
      attentionRepliesCallback.current?.({scope: attentionScope, stale: true});
      throw new Error("Thread reset recovery required before merge");
    }
    if (parsed.stale) attentionRepliesCallback.current?.({scope: attentionScope, stale: true});
    const priorItems = Object.values(threadRef.current.items);
    const priorGUIDs = new Set(priorItems.map((item) => item.guid));
    const priorKeys = new Set(priorItems.map(threadItemKey));
    if (!parsed.stale && mode === "before") {
      for (const item of parsed.items) if (!priorGUIDs.has(item.guid)) historicalThreadGUIDs.current.add(item.guid);
    }
    const arrivals = mode === "after" && !parsed.stale
      ? parsed.items.filter((item) => !item.retracted && !priorGUIDs.has(item.guid) && !priorKeys.has(threadItemKey(item))).length
      : 0;
    const previousEpoch = threadRef.current.epoch;
    if (previousEpoch !== null && previousEpoch !== parsed.epoch && mode !== "newest") {
      throw new Error("Thread reset recovery required before merge");
    }
    const replaceWindow = replace || mode === "newest";
    const safePage = parsed.stale && scrubOnlyStale
      ? { ...parsed, items: parsed.items.filter((item) => item.retracted) }
      : parsed;
    const next = {
      ...mergeThread(threadRef.current, safePage, mode, { replace: replaceWindow, stale: parsed.stale }),
      invalidated: parsed.stale ? threadRef.current.invalidated : undefined,
      scope: threadScope,
    };
    if (replaceWindow) {
      threadGenerationRef.current += 1;
      earlierRequestRef.current?.abort();
      earlierRequestRef.current = null;
      setLoadingEarlier(false);
      loadingEarlierRef.current = false;
      pendingAnchorRef.current = null;
    }
    if (mode !== "before") {
      setThreadVerified(true);
    }
    if (mode !== "before") setThreadStale(parsed.stale);
    if (mode === "newest" && replaceWindow && followingThreadRef.current) pendingLatestScrollRef.current = true;
    threadRef.current = next;
    setThread(next);
    const saved = saveThread(next);
    if (arrivals && !followingThreadRef.current) {
      if (unseenThreadItemsRef.current === 0) setThreadAnnouncement("New messages are available.");
      unseenThreadItemsRef.current += arrivals;
      setUnseenThreadItems(unseenThreadItemsRef.current);
    }
    return { next, page: parsed, mode, saved, epochChanged: previousEpoch !== null && previousEpoch !== parsed.epoch };
  }, [attentionScope, threadScope]);

  useEffect(() => {
    const callback = attentionRepliesCallback.current;
    if (!callback || !attentionScope) return;
    if (!attentionAvailable || threadStale || !threadVerified || threadRecovery !== "none" ||
        selectedLane !== THREAD_LANE || savedOpen) {
      callback({scope: attentionScope, stale: true});
      return;
    }
    const instinct = lanes.find((item) => item.id === THREAD_LANE && validLaneRevision(item.revision));
    if (!instinct) return;
    const route = attentionRouteFor(instinct);
    const visibleGUIDs = new Set<string>();
    if (active && documentVisible && document.visibilityState === "visible") {
      const root = scrollRef.current?.getNode() ?? null;
      const container = root?.getBoundingClientRect() ?? {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
      const viewport = {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
      for (const node of document.querySelectorAll<HTMLElement>('[data-testid="thread-item"][data-guid]')) {
        const guid = node.dataset.guid;
        if (guid && isSufficientlyVisible(node.getBoundingClientRect(), container, viewport)) visibleGUIDs.add(guid);
      }
    }
    const replies = attentionThreadItems.filter((item) => !item.from_me).map((item) => ({
      route,
      guid: item.guid,
      ...(item.turn?.answers ? {turn: item.turn.answers} : {}),
      ...(historicalThreadGUIDs.current.has(item.guid) ? {historical: true} : {}),
      ...(visibleGUIDs.has(item.guid) ? {read: true} : {}),
      retracted: item.retracted,
    }));
    callback({scope: attentionScope, replies});
    historicalThreadGUIDs.current.clear();
  }, [active, documentVisible, attentionScope, attentionAvailable, attentionThreadItems, lanes, savedOpen,
    selectedLane, threadRecovery, threadStale, threadVerified]);

  const recoverCleanHead = useCallback(async (signal: AbortSignal, expectedEpoch: string | null) => {
    try {
      const response = await chat<unknown>({ op: "thread", lane: THREAD_LANE, limit: 200 }, signal);
      if (signal.aborted) return false;
      const page = parseThreadPage(response, "newest");
      if (page.reset || page.stale || (expectedEpoch !== null && page.epoch !== expectedEpoch)) {
        setThreadRecoveryState("blocked");
        setThreadStale(true);
        return false;
      }
      const applied = applyThread(response, "newest", true);
      if (applied.saved) clearThreadInvalidation();
      recoveryEpochRef.current = null;
      setThreadRecoveryState("none");
      setThreadStale(false);
      return true;
    } catch {
      if (!signal.aborted) {
        setThreadRecoveryState("blocked");
        setThreadStale(true);
      }
      return false;
    }
  }, [applyThread, setThreadRecoveryState]);

  useLayoutEffect(() => {
    const node = scrollRef.current?.getNode();
    if (!node) return;
    if (pendingLatestScrollRef.current) {
      node.scrollTop = node.scrollHeight;
      pendingLatestScrollRef.current = false;
      readingAnchorRef.current = [];
      if (pendingJumpFocusRef.current) {
        const active = document.activeElement;
        if (active === document.body || active === jumpButtonRef.current) node.focus({ preventScroll: true });
      }
      pendingJumpFocusRef.current = false;
      pendingAnchorRef.current = null;
      return;
    }
    const anchor = pendingAnchorRef.current;
    if (!anchor) return;
    restoreThreadAnchor(node, anchor);
    readingAnchorRef.current = anchor;
    pendingAnchorRef.current = null;
  }, [threadItems]);

  useEffect(() => {
    if (selectedLane !== THREAD_LANE || !threadSupported || savedOpen || loadingLanes || threadRecoveryRef.current === "blocked") return;
    if (threadRef.current.scope !== threadScope) return;
    if (threadRef.current.after === null && Object.keys(threadRef.current.items).length > 0 && threadRecoveryRef.current === "none") return;
    const controller = new AbortController();
    const { signal } = controller;
    const run = async () => {
      let delay = POLL_ERROR_MIN;
      let lastSync = Date.now();
      let draining = false;
      while (!signal.aborted) {
        if (threadRecoveryRef.current === "blocked") break;
        const jump = jumpLockRef.current;
        if (jump) {
          await jump.promise;
          continue;
        }
        if (document.hidden) {
          await foreground(signal);
          if (Date.now() - lastSync > THREAD_STALE_MS) draining = true;
          continue;
        }
        const cursor = threadRef.current.after;
        const mode: ThreadMode = cursor ? "after" : "newest";
        const generation = threadGenerationRef.current;
        const request = new AbortController();
        forwardRequestRef.current = request;
        const cancelRequest = () => request.abort();
        signal.addEventListener("abort", cancelRequest, { once: true });
        try {
          const page = await chat<unknown>(
            {
              op: "thread",
              lane: THREAD_LANE,
              limit: mode === "after" && draining ? 200 : 100,
              ...(mode === "after" ? { after: cursor, ...(!draining ? { wait_ms: 6000 } : {}) } : {}),
            },
            request.signal,
          );
          if (signal.aborted) break;
          if (generation !== threadGenerationRef.current) continue;
          const parsed = parseThreadPage(page, mode);
          const expectedEpoch = threadRef.current.epoch;
          if (threadRecoveryRef.current === "required") {
            const expected = recoveryEpochRef.current;
            if (parsed.reset || parsed.stale || (expected !== null && parsed.epoch !== expected)) {
              setThreadRecoveryState("blocked");
              setThreadStale(true);
              break;
            }
            const applied = applyThread(page, "newest", true);
            if (applied.saved) clearThreadInvalidation();
            recoveryEpochRef.current = null;
            setThreadRecoveryState("none");
            setThreadStale(false);
            draining = false;
            lastSync = Date.now();
            delay = POLL_ERROR_MIN;
            continue;
          }
          if (parsed.reset || (mode !== "newest" && expectedEpoch !== null && parsed.epoch !== expectedEpoch)) {
            beginThreadRecovery(parsed.epoch);
            const recovered = await recoverCleanHead(signal, parsed.epoch);
            if (!recovered) break;
            draining = false;
            lastSync = Date.now();
            delay = POLL_ERROR_MIN;
            continue;
          }
          if (mode === "newest" && parsed.stale) {
            beginThreadRecovery(parsed.epoch);
            setThreadRecoveryState("blocked");
            setThreadStale(true);
            break;
          }
          if (parsed.stale) {
            applyThread(page, mode, false, true);
            draining = false;
            await pause(delay, signal);
            delay = Math.min(POLL_MAX, delay * 2);
            continue;
          }
          if (mode === "after" && parsed.has_more && parsed.next_after === cursor) throw new Error("Thread cursor did not advance");
          const applied = applyThread(page, mode, mode === "newest", parsed.stale);
          if (applied.epochChanged && mode !== "newest" && !applied.page.reset) {
            draining = true;
            continue;
          }
          if (applied.page.stale) {
            draining = false;
            await pause(delay, signal);
            delay = Math.min(POLL_MAX, delay * 2);
            continue;
          }
          draining = applied.mode === "after" && applied.page.has_more;
          if (applied.mode === "newest" && applied.saved) clearThreadInvalidation();
          lastSync = Date.now();
          delay = POLL_ERROR_MIN;
          setThreadStale(false);
        } catch (error) {
          if (signal.aborted) break;
          if (request.signal.aborted) continue;
          if (generation !== threadGenerationRef.current) continue;
          const failure = error as { status?: number; body?: { error?: string } };
          if (failure.status === 400 && failure.body?.error === "invalid operation") {
            const hasVerifiedMatchingWindow = threadRef.current.scope === threadScope &&
              typeof threadRef.current.after === "string" && threadRef.current.after.length > 0;
            if (!hasVerifiedMatchingWindow) {
              setThreadSupported(false);
              break;
            }
          }
          setThreadStale(true);
          if (mode === "newest") {
            setThreadRecoveryState("blocked");
            break;
          }
          draining = false;
          await pause(delay, signal);
          delay = Math.min(POLL_MAX, delay * 2);
        } finally {
          signal.removeEventListener("abort", cancelRequest);
          if (forwardRequestRef.current === request) forwardRequestRef.current = null;
        }
      }
    };
    void run();
    return () => controller.abort();
  }, [selectedLane, threadSupported, savedOpen, applyThread, beginThreadRecovery, recoverCleanHead, setThreadRecoveryState, loadingLanes, threadRetry, threadRecoveryWake, thread.scope, threadScope]);

  const loadEarlier = async () => {
    const cursor = threadRef.current.before;
    if (!cursor || loadingEarlierRef.current) return;
    const earlierHadFocus = document.activeElement === earlierButtonRef.current;
    enterThreadReading();
    const generation = threadGenerationRef.current;
    const request = new AbortController();
    earlierRequestRef.current = request;
    loadingEarlierRef.current = true;
    setLoadingEarlier(true);
    setEarlierError(false);
    try {
      const response = await chat<unknown>({ op: "thread", lane: THREAD_LANE, before: cursor, limit: 100 }, request.signal);
      if (request.signal.aborted || generation !== threadGenerationRef.current || threadRef.current.before !== cursor) return;
      const parsed = parseThreadPage(response, "before");
      if (parsed.reset || (threadRef.current.epoch !== null && parsed.epoch !== threadRef.current.epoch)) {
        beginThreadRecovery(parsed.epoch);
        return;
      }
      if (parsed.stale) {
        applyThread(response, "before", false, true);
        setEarlierError(true);
        return;
      }
      if (parsed.has_earlier && parsed.prev_before === cursor) throw new Error("Earlier cursor did not advance");
      const node = scrollRef.current?.getNode();
      if (node) pendingAnchorRef.current = captureThreadAnchors(node);
      const { page } = applyThread(response, "before");
      if (!page.has_earlier && earlierHadFocus) requestAnimationFrame(() => {
        const active = document.activeElement;
        if (active === document.body || active === earlierButtonRef.current) {
          scrollRef.current?.getNode()?.focus({ preventScroll: true });
        }
      });
    } catch {
      pendingAnchorRef.current = null;
      attentionRepliesCallback.current?.({scope: attentionScope, stale: true});
      if (generation === threadGenerationRef.current && !request.signal.aborted) setEarlierError(true);
    } finally {
      if (earlierRequestRef.current === request) earlierRequestRef.current = null;
      if (generation === threadGenerationRef.current) {
        loadingEarlierRef.current = false;
        setLoadingEarlier(false);
      }
    }
  };

  const jumpToLatest = async () => {
    const jumpHadFocus = document.activeElement === jumpButtonRef.current;
    const intent = ++threadIntentRef.current;
    jumpRequestRef.current?.abort();
    jumpLockRef.current?.finish();
    let finish!: () => void;
    const promise = new Promise<void>((resolve) => { finish = resolve; });
    const lock = { promise, finish };
    jumpLockRef.current = lock;
    threadGenerationRef.current += 1;
    earlierRequestRef.current?.abort();
    earlierRequestRef.current = null;
    setLoadingEarlier(false);
    loadingEarlierRef.current = false;
    pendingAnchorRef.current = null;
    forwardRequestRef.current?.abort();
    const request = new AbortController();
    jumpRequestRef.current = request;
    setLatestError(false);
    setLoadingLatest(true);
    try {
      const response = await chat<unknown>(
        { op: "thread", lane: THREAD_LANE, limit: 200 },
        request.signal,
      );
      const page = parseThreadPage(response, "newest");
      const currentEpoch = threadRef.current.epoch;
      const recovering = threadRecoveryRef.current !== "none" || !threadVerified;
      let appliedHead = false;
      if (recovering) {
        const expected = recoveryEpochRef.current;
        if (page.reset || page.stale || (expected !== null && page.epoch !== expected)) {
          setThreadRecoveryState("blocked");
          setThreadStale(true);
          setLatestError(true);
          return;
        }
        if (request.signal.aborted || intent !== threadIntentRef.current) return;
        followingThreadRef.current = true;
        setThreadReading(false);
        pendingJumpFocusRef.current = jumpHadFocus;
        const applied = applyThread(response, "newest", true);
        if (applied.saved) clearThreadInvalidation();
        recoveryEpochRef.current = null;
        setThreadRecoveryState("none");
        setThreadRecoveryWake((value) => value + 1);
        appliedHead = true;
      } else if (page.reset || (currentEpoch !== null && page.epoch !== currentEpoch)) {
        beginThreadRecovery(page.epoch);
        pendingJumpFocusRef.current = jumpHadFocus;
        const recovery = new AbortController();
        recoveryRequestRef.current = recovery;
        const recovered = await recoverCleanHead(recovery.signal, page.epoch);
        if (recoveryRequestRef.current === recovery) recoveryRequestRef.current = null;
        if (recovered) {
          setLatestError(false);
          followingThreadRef.current = true;
          readingAnchorRef.current = [];
          setThreadReading(false);
          setThreadAnnouncement("Showing the latest messages.");
        } else {
          setLatestError(true);
        }
        return;
      }
      if (page.stale) {
        applyThread(response, "after", false, true);
        setThreadStale(true);
        setLatestError(true);
        return;
      }
      if (!appliedHead) {
        if (request.signal.aborted || intent !== threadIntentRef.current) return;
        followingThreadRef.current = true;
        setThreadReading(false);
        pendingJumpFocusRef.current = jumpHadFocus;
        const applied = applyThread(response, "newest", true);
        if (applied.saved) clearThreadInvalidation();
      }
      setThreadStale(false);
      setLatestError(false);
      followingThreadRef.current = true;
      readingAnchorRef.current = [];
      setThreadReading(false);
      unseenThreadItemsRef.current = 0;
      setUnseenThreadItems(0);
      setThreadAnnouncement("Showing the latest messages.");
    } catch (error) {
      if (!request.signal.aborted && intent === threadIntentRef.current) {
        const failure = error as { status?: number; body?: { error?: string } };
        if (failure.status === 400 && failure.body?.error === "invalid operation") {
          const hasVerifiedMatchingWindow = threadRef.current.scope === threadScope &&
            typeof threadRef.current.after === "string" && threadRef.current.after.length > 0;
          if (!hasVerifiedMatchingWindow) {
            setThreadSupported(false);
            setThreadVerified(false);
            setThreadStale(false);
            setLatestError(false);
            setThreadRecoveryState("none");
            recoveryEpochRef.current = null;
            return;
          }
        }
        setLatestError(true);
      }
    } finally {
      if (jumpRequestRef.current === request) jumpRequestRef.current = null;
      if (jumpLockRef.current === lock) jumpLockRef.current = null;
      finish();
      if (intent === threadIntentRef.current) setLoadingLatest(false);
    }
  };

  useEffect(() => {
    if (selectedLane !== THREAD_LANE || loadingLanes) return;
    if (threadRef.current.scope !== threadScope) {
      beginThreadRecovery(null, false, true, isVerifiedPairingChange(threadRef.current.scope, revision));
    } else if (threadRef.current.invalidated) {
      beginThreadRecovery(threadRef.current.epoch, true, true);
    } else if (threadRef.current.after === null && Object.keys(threadRef.current.items).length > 0) {
      beginThreadRecovery(null, true, true);
    } else {
      setThreadVerified(threadRef.current.after !== null || (
        Object.keys(threadRef.current.items).length === 0 && threadRecoveryRef.current === "none"
      ));
    }
  }, [selectedLane, threadScope, revision, loadingLanes, beginThreadRecovery]);

  useEffect(() => { historicalThreadGUIDs.current.clear(); }, [threadScope]);

  const refreshLanes = useCallback(async (retryThreadSupport = false) => {
    const read = ++laneRead.current;
    if (retryThreadSupport) threadSupportRetryPending.current = true;
    try {
      const result = await chat<{ lanes: Lane[] }>({ op: "lanes" });
      if (read !== laneRead.current) return;
      if (!Array.isArray(result.lanes)) throw new Error("Invalid destinations");
      if (threadSupportRetryPending.current) {
        threadSupportRetryPending.current = false;
        setThreadSupported(true);
      }
      lanesRef.current = result.lanes;
      setLanes(result.lanes);
      setRelayReachable(true);
      setLaneError("");
      if (!document.hidden) setAppRefresh((value) => value + 1);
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

  useEffect(() => {
    attentionContextCallback.current?.({scope: attentionScope, available: attentionAvailable, routes: attentionRoutes});
  }, [attentionScope, attentionAvailable, attentionRoutes]);

  useEffect(() => {
    if (!attentionRoute || loadingLanes || !relayReachable) return;
    const destination = lanes.find((item) => item.revision === attentionRoute);
    if (!destination || !attentionRoutes.includes(attentionRoute)) return;
    setSelectedLane(destination.id);
    setSavedSelected(false);
    attentionRouteConsumed.current?.();
  }, [attentionRoute, attentionRoutes, lanes, loadingLanes, relayReachable]);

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
      const destination = lanes.find((item) => item.id === laneId);
      const turn = turnsRef.current[laneId]?.find((item) => item.id === id);
      if (result.state === "replied" && result.reply?.trim() && destination &&
          validLaneRevision(destination.revision) && turn?.revision === destination.revision &&
          (!result.revision || result.revision === destination.revision)) {
        pendingReceiptAttention.current.push({
          scope: attentionScope,
          reply: {route: attentionRouteFor(destination), turn: id},
          suppressAlerts: laneId === THREAD_LANE && !threadVerified,
        });
      }
    },
    [updateTurn, lanes, attentionScope, threadVerified],
  );

  useLayoutEffect(() => {
    const pending = pendingReceiptAttention.current.splice(0);
    if (!pending.length) return;
    const selectedRoute = lanes.find((item) => item.id === selectedLane)?.revision;
    if (active && documentVisible && document.visibilityState === "visible" && followingThreadRef.current &&
        pending.some(({reply}) => reply.route === selectedRoute)) {
      scrollRef.current?.scrollToEnd({animated: false});
    }
    const root = scrollRef.current?.getNode() ?? null;
    const container = root?.getBoundingClientRect() ?? {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const viewport = {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const visible = new Set<string>();
    if (active && documentVisible && document.visibilityState === "visible") {
      for (const node of document.querySelectorAll<HTMLElement>('[data-attention-receipt="true"]')) {
        const route = node.dataset.attentionRoute;
        const turn = node.dataset.attentionTurn;
        if (route && turn && isSufficientlyVisible(node.getBoundingClientRect(), container, viewport)) {
          visible.add(route + ":" + turn);
        }
      }
    }
    for (const event of pending) {
      const key = event.reply.route + ":" + event.reply.turn;
      attentionRepliesCallback.current?.({
        scope: event.scope,
        replies: [visible.has(key) ? {...event.reply, read: true} : event.reply],
        suppressAlerts: event.suppressAlerts,
      });
    }
  }, [turns, active, documentVisible, attentionScope, lanes, selectedLane]);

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
      threadGenerationRef.current += 1;
      forwardRequestRef.current?.abort();
      jumpRequestRef.current?.abort();
      recoveryRequestRef.current?.abort();
      jumpLockRef.current?.finish();
      jumpLockRef.current = null;
      objectUrlsRef.current.forEach(URL.revokeObjectURL);
      objectUrlsRef.current.clear();
    };
  }, []);

  const setDraft = (value: string) =>
    setDrafts((all) => ({
      ...all,
      [selectedLane]: {
        text: value,
        replyTo: all[selectedLane]?.replyTo ?? null,
      },
    }));

  const selectFile = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    if (!files.length) return;
    if (!lane?.attachments) {
      setAttachmentNotice("Attachments are unavailable for this destination.");
      return;
    }
    const existing = uploads[selectedLane] ?? [];
    const allFiles = [...existing.map((item) => item.file), ...files];
    const allowed = lane.attachment_kinds ??
      (lane.attachments ? ["image", "video", "file"] : []);
    if (allFiles.length > ATTACHMENT_COUNT_LIMIT) {
      setAttachmentNotice("A message can contain at most 10 attachments.");
      return;
    }
    if (allFiles.length > 1 && lane.multiple_attachments !== true) {
      setAttachmentNotice("This destination supports one attachment per message.");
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
    setAttachmentNotice("");
    const next = [
      ...existing,
      ...files.map((file) => ({
        file,
        preview: file.type.startsWith("image/")
          ? URL.createObjectURL(file)
          : undefined,
      })),
    ];
    setUploads((all) => ({
      ...all,
      [selectedLane]: next,
    }));
  };

  const clearUpload = (index: number) => {
    const current = uploads[selectedLane] ?? [];
    const removed = current[index];
    if (removed?.preview) URL.revokeObjectURL(removed.preview);
    setUploads((all) => ({
      ...all,
      [selectedLane]: current.filter((_, position) => position !== index),
    }));
  };

  const cancelQueued = (turn: ChatTurn) => {
    if (dispatching.current.has(turn.id)) return;
    queuedFiles.current.delete(turn.id);
    commitTurns((current) => withoutTurn(current, turn.lane, turn.id));
  };
  const dispatch = async (turn: ChatTurn) => {
    const { id, lane: laneId, text } = turn;
    if (dispatching.current.has(id)) return;
    const destination = lanes.find((item) => item.id === laneId);
    if (laneId === THREAD_LANE && (!destination || !turnMatchesRevision(turn, destination.revision))) {
      updateTurn(laneId, id, {
        state: "not_sent",
        error: "The destination changed. Nothing was sent.",
      });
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
        error: "Reattach every file before sending.",
      });
      return;
    }
    // Save the exact ID and recipient before the adapter can see any bytes.
    const snapshot = turnsRef.current;
    const reserved = {
      ...snapshot,
      [laneId]: (snapshot[laneId] ?? []).map((t) =>
        t.id === id ? { ...t, state: "sending" as const } : t,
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
      const currentDestination = lanesRef.current.find((item) => item.id === laneId);
      if (laneId === THREAD_LANE && (!currentDestination || !turnMatchesRevision(turn, currentDestination.revision))) {
        updateTurn(laneId, id, {
          state: "not_sent",
          error: "The destination changed. Nothing was sent.",
        });
        return;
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
    if (!lane || !canCompose || pairingChangePending) return;
    const currentLane = lanesRef.current.find((item) => item.id === lane.id);
    if (lane.id === THREAD_LANE && (!currentLane || currentLane.revision !== lane.revision)) {
      setSendError("The destination changed. Refresh this conversation before sending.");
      return;
    }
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
    const turn: ChatTurn = {
      id: newId(),
      lane: lane.id,
      text: messageText,
      state: "queued",
      revision: lane.revision,
      createdAt: Date.now(),
      attachmentName: laneUploads[0]?.file.name,
      attachmentNames: laneUploads.map((item) => item.file.name),
      replyTo: quote
        ? { lane: quote.lane, kind: quote.kind, id: quote.id }
        : undefined,
      replyRevision: quote?.revision,
      replyText: quote?.text,
    };
    // Mark the persisted draft before recording its turn or contacting the
    // relay. On reload only the matching durable turn consumes this draft.
    if (!saveComposer({
      drafts: { ...drafts, [lane.id]: { ...drafts[lane.id], text, sendingTurnId: turn.id } },
      quotes,
    })) {
      setComposerSaveFailed(true);
      setSendError("Couldn’t save the draft. Nothing was sent.");
      return;
    }
    if (hasUpload) queuedFiles.current.set(turn.id, laneUploads.map((item) => item.file));
    const queued = {
      ...turnsRef.current,
      [lane.id]: [...(turnsRef.current[lane.id] ?? []), turn],
    };
    if (!saveTurns(queued)) {
      queuedFiles.current.delete(turn.id);
      setSendError("Couldn’t save the draft. Nothing was sent.");
      return;
    }
    turnsRef.current = queued;
    setTurns(queued);
    cancelDraft();
    if (lane.online) void dispatch(turn);
    requestAnimationFrame(() =>
      scrollRef.current?.scrollToEnd({ animated: true }),
    );
  };

  const cancelDraft = () => {
    for (const item of laneUploads) if (item.preview) URL.revokeObjectURL(item.preview);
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

  useEffect(() => { attentionReadReceipts.current.clear(); }, [attentionScope]);
  useEffect(() => {
    if (!active || !documentVisible || !attentionAvailable || !attentionScope || document.visibilityState !== "visible" ||
        typeof IntersectionObserver === "undefined") return;
    const scrollRoot = scrollRef.current?.getNode() ?? null;
    const nodes = [...document.querySelectorAll<HTMLElement>('[data-attention-receipt="true"]')];
    const container = scrollRoot?.getBoundingClientRect() ?? {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const viewport = {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const thresholds = readIntersectionThresholds(nodes.map((node) => node.getBoundingClientRect()), container, viewport);
    const observer = new IntersectionObserver((entries) => {
      if (!attentionActiveRef.current || document.visibilityState !== "visible") return;
      const replies: AttentionReply[] = [];
      for (const entry of entries) {
        if (!entry.isIntersecting || !entry.target.isConnected) continue;
        const node = entry.target as HTMLElement;
        const currentContainer = scrollRoot?.getBoundingClientRect() ?? container;
        if (!isSufficientlyVisible(node.getBoundingClientRect(), currentContainer, viewport)) continue;
        const route = node.dataset.attentionRoute;
        const turn = node.dataset.attentionTurn;
        if (!route || !turn || !attentionRoutes.includes(route) || attentionReadReceipts.current.has(route + ":" + turn)) continue;
        attentionReadReceipts.current.add(route + ":" + turn);
        replies.push({route, turn, ...(node.dataset.attentionGuid ? {guid: node.dataset.attentionGuid} : {}), read: true});
      }
      if (replies.length) attentionRepliesCallback.current?.({scope: attentionScope, replies});
    }, {root: scrollRoot, threshold: thresholds});
    nodes.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [active, documentVisible, attentionAvailable, attentionRoutes, attentionScope, receiptObserverVersion, selectedLane]);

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
              onPress={() => void refreshLanes(selectedLane === THREAD_LANE)}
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
              if (selectedLane === THREAD_LANE && item.id !== THREAD_LANE) invalidateThreadReads();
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
        <button type="button" aria-pressed={!savedSelected} onClick={() => { if (savedSelected) invalidateThreadReads(); setSavedSelected(false); }}>Messages</button>
        <button type="button" aria-pressed={savedSelected} onClick={() => { if (!savedSelected) invalidateThreadReads(); setSavedSelected(true); }}>Mairon</button>
      </div>}
      {savedLane?.revision && <AppConversation key={savedLane.revision} revision={savedLane.revision} active={savedOpen} connected={relayReachable && savedLane.online === true} refreshKey={appRefresh} reconnect={() => void refreshLanes()} />}
      {!savedOpen && <><View className="chat-thread">
        {laneError && (
          <View className="chat-banner chat-banner--error">
            <ShieldAlert size={16} />
            <Text>{laneError}</Text>
            <Pressable
              className="chat-banner__action"
              onPress={() => void refreshLanes(selectedLane === THREAD_LANE)}
            >
              <Text>Retry</Text>
            </Pressable>
          </View>
        )}
        {threadMode && threadStale && (
          <View className="chat-banner chat-banner--notice" role="status">
            <Text>
              {threadRecovery === "required"
                ? "Refreshing the conversation…"
                : threadVerified && thread.syncedAt
                ? "The conversation could not be fully synchronized. Last complete check at " + formatTime(thread.syncedAt) + "."
                : "The conversation could not be loaded."}
            </Text>
            {threadRecovery !== "required" && (
              <Pressable className="chat-banner__action" onPress={() => {
                if (threadRecovery === "blocked") void jumpToLatest();
                else setThreadRetry((attempt) => attempt + 1);
              }}>
                <Text>{threadRecovery === "blocked" ? "Retry latest" : "Retry sync"}</Text>
              </Pressable>
            )}
          </View>
        )}
        {threadMode && threadAnnouncement && (
          <View className="chat-thread__announcement" role="status" aria-live="polite">
            <Text>{threadAnnouncement}</Text>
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
          onScroll={onThreadScroll}
          onUserScrollIntent={onThreadScrollIntent}
          onScrollPointerDown={onThreadPointerDown}
          onScrollPointerUp={onThreadPointerUp}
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
                <button
                  ref={earlierButtonRef}
                  type="button"
                  className="chat-thread__earlier"
                  data-testid="thread-load-earlier"
                  disabled={loadingEarlier}
                  onClick={() => void loadEarlier()}
                >
                  {loadingEarlier ? "Loading…" : earlierError ? "Retry earlier" : "Load earlier messages"}
                </button>
              )}
              {threadMode && !thread.hasEarlier && threadItems.length > 0 && (
                <View className="chat-thread__beginning" role="status">
                  <Text>Beginning of available history</Text>
                </View>
              )}
              {threadMode && (
                <ThreadMessages
                  key={revision ?? "legacy"}
                  items={threadItems}
                  retractedGUIDs={thread.retractedGUIDs}
                  lane={THREAD_LANE}
                  laneName={lane?.name ?? "Instinct"}
                  onNavigate={enterThreadReading}
                  attentionRoute={validLaneRevision(revision) ? revision : undefined}
                  attentionScope={attentionScope}
                  attentionActive={active && documentVisible && threadVerified &&
                    selectedLane === THREAD_LANE && !savedOpen && !threadStale && threadRecovery === "none"}
                  onVisibleReplies={markVisibleAttentionReplies}
                />
              )}
              {visibleTurns.map((turn) => (
                <View key={turn.lane + ":" + turn.id} className="chat-exchange">
                  <View className="chat-message chat-message--outgoing">
                    {turn.replyTo && turn.replyText && (
                      <div className="chat-message__quoted">
                        <span>Replying to</span>
                        <Text>{turn.replyText}</Text>
                      </div>
                    )}
                    <Text className="chat-message__text"><ChatLinkText text={turn.text} /></Text>
                    {(turn.attachmentNames ??
                      (turn.attachmentName ? [turn.attachmentName] : [])
                    ).map((name) => (
                      <View key={name} className="chat-message__attachment">
                        <Paperclip size={15} />
                        <Text>{name}</Text>
                      </View>
                    ))}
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
                    <div data-attention-receipt="true"
                      data-attention-route={validLaneRevision(lane?.revision) && turn.revision === lane.revision ? lane.revision : undefined}
                      data-attention-turn={turn.id} data-attention-guid={turn.replyId || undefined}>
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
                    </div>
                  )}
                  {turn.state === "queued" && (
                    <div className="chat-delivery-note">
                      <span>
                        {lane?.online
                          ? "Ready when you are"
                          : "Queued for " + (lane?.name || turn.lane)}
                      </span>
                      {lane?.online && (
                        <button onClick={() => void dispatch(turn)}>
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
                  {turn.state === "not_sent" && (
                    <View className="chat-delivery-note chat-delivery-note--error">
                      <ShieldAlert size={14} />
                      <Text>{turn.error || "This message was not sent."}</Text>
                    </View>
                  )}
                </View>
              ))}
            </View>
          )}
        </ScrollView>
        {threadMode && threadReading && (
          <div className="chat-thread__latest" role="group" aria-label="Latest messages">
            {latestError && <span role="status">Latest messages could not be loaded.</span>}
            <button ref={jumpButtonRef} type="button" data-testid="thread-jump-latest" onClick={() => void jumpToLatest()} disabled={loadingLatest}>
              {loadingLatest ? "Loading latest…" : latestError ? "Retry latest" : unseenThreadItems > 0 ? "New messages · Jump to latest" : "Jump to latest"}
            </button>
          </div>
        )}
      </View>
      <View className="chat-composer">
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
                {threadMode && !threadVerified ? "Earlier message" : quote.text}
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
        )}
        {attachmentNotice && (
          <Text className="chat-composer__notice">{attachmentNotice}</Text>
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
              !lane?.attachments ||
              (!lane.multiple_attachments && laneUploads.length >= 1) ||
              laneUploads.length >= ATTACHMENT_COUNT_LIMIT
            }
          >
            <FilePlus2 size={19} />
          </Pressable>
          <input
            ref={fileRef}
            className="chat-file-input"
            type="file"
            multiple={lane?.multiple_attachments === true}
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
              onPress={cancelDraft}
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
      </View></>}
    </View>
  );
}
