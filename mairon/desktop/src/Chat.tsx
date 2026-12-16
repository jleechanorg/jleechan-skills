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
import { ChatLinkText } from "./ChatLinkText";
import { ThreadMessages } from "./ThreadMessages";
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
import "./chat.css";
import {AppConversation} from "./AppConversation";
import type {AttentionUpdate, ChatAttentionContext} from "./attentionRuntime.ts";
import type {Reply as AttentionReply} from "./attention.ts";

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

type ScrollHandle = { scrollToEnd: (options?: { animated?: boolean }) => void; getNode: () => HTMLDivElement | null };
const ScrollView = forwardRef<
  ScrollHandle,
  Children & { contentContainerClassName?: string }
>(({ children, className, contentContainerClassName }, ref) => {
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

export default function Chat({ icon, active = true, attentionRoute = "", onAttentionContext,
  onAttentionReplies, onAttentionRouteConsumed }: {icon: string} & AttentionCallbacks) {
  const [lanes, setLanes] = useState<Lane[]>([]);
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
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [filePreviews, setFilePreviews] = useState<Record<string, FilePreview>>({});
  const [mediaErrors, setMediaErrors] = useState<Record<string, boolean>>({});
  const [loadingLanes, setLoadingLanes] = useState(true);
  const [laneError, setLaneError] = useState("");
  const [sendError, setSendError] = useState("");
  const [composerSaveFailed, setComposerSaveFailed] = useState(false);
  const [attachmentNotice, setAttachmentNotice] = useState("");
  const [thread, setThread] = useState<ThreadState>(() => loadThread());
  const [threadSupported, setThreadSupported] = useState(true);
  const [threadStale, setThreadStale] = useState(false);
  const [attentionThreadVerified, setAttentionThreadVerified] = useState(false);
  const historicalThreadGUIDs = useRef(new Set<string>());
  const attentionContextCallback = useRef(onAttentionContext);
  const attentionRepliesCallback = useRef(onAttentionReplies);
  const attentionRouteConsumed = useRef(onAttentionRouteConsumed);
  const attentionReadReceipts = useRef(new Set<string>());
  const attentionActiveRef = useRef(active);
  attentionActiveRef.current = active;
  useEffect(() => { attentionContextCallback.current = onAttentionContext; }, [onAttentionContext]);
  useEffect(() => { attentionRepliesCallback.current = onAttentionReplies; }, [onAttentionReplies]);
  useEffect(() => { attentionRouteConsumed.current = onAttentionRouteConsumed; }, [onAttentionRouteConsumed]);
  const markVisibleAttentionReplies = useCallback((scope: string, replies: AttentionReply[]) => {
    attentionRepliesCallback.current?.({scope, replies});
  }, []);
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
  const attentionLanes = useMemo(
    () => lanes.filter((item): item is Lane & {revision: string} => validLaneRevision(item.revision)),
    [lanes],
  );
  const attentionRoutes = useMemo(() => [...new Set(attentionLanes.map(attentionRouteFor))].sort(), [attentionLanes]);
  const attentionScope = attentionRoutes.length ? JSON.stringify(attentionRoutes) : "";
  const attentionAvailable = relayReachable && !loadingLanes;
  const savedLane = lanes.find(item => item.id === "instinct" && item.app_history === true && item.revision);
  const savedOpen = !!savedLane && selectedLane === "instinct" && savedSelected;
  const laneTurns = turns[selectedLane] ?? [];
  const threadMode = selectedLane === THREAD_LANE && threadSupported;
  const threadItems = useMemo(
    () => (threadMode ? threadList(thread) : []),
    [thread, threadMode],
  );
  const attentionThreadItems = useMemo(() => threadList(thread), [thread]);
  const visibleTurns = threadMode ? uncoveredTurns(laneTurns, thread) : laneTurns;
  const lastReply = laneTurns.at(-1)?.reply;
  const lastThreadGuid = threadItems.at(-1)?.guid;
  useEffect(() => {
    scrollRef.current?.scrollToEnd({ animated: false });
  }, [selectedLane, lastReply, laneTurns.length, lastThreadGuid]);
  const text = drafts[selectedLane]?.text ?? "";
  const quote = quotes[selectedLane] ?? null;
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
    canCompose && !uploadLimitError && !replyLimitError && Boolean(lane);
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

  const applyThread = useCallback((page: unknown, mode: ThreadMode) => {
    const parsed = parseThreadPage(page);
    const flags = page && typeof page === "object" ? page as {stale?: unknown; reset?: unknown} : {};
    const verified = flags.stale !== true && flags.reset !== true;
    if (verified && mode === "before") {
      const existing = new Set(Object.values(threadRef.current.items).map((item) => item.guid));
      for (const item of parsed.items) if (!existing.has(item.guid)) historicalThreadGUIDs.current.add(item.guid);
    }
    const next = mergeThread(threadRef.current, parsed, mode);
    threadRef.current = next;
    setThread(next);
    saveThread(next);
    if (verified) setAttentionThreadVerified(true);
    else {
      setAttentionThreadVerified(false);
      attentionRepliesCallback.current?.({scope: attentionScope, stale: true});
    }
  }, [attentionScope]);

  useEffect(() => {
    const callback = attentionRepliesCallback.current;
    if (!callback || !attentionScope) return;
    if (!attentionAvailable || threadStale || !attentionThreadVerified) {
      callback({scope: attentionScope, stale: true});
      return;
    }
    const instinct = lanes.find((item) => item.id === THREAD_LANE && validLaneRevision(item.revision));
    if (!instinct) return;
    const route = attentionRouteFor(instinct);
    const replies = attentionThreadItems.filter((item) => !item.from_me).map((item) => ({
      route,
      guid: item.guid,
      ...(item.turn?.answers ? {turn: item.turn.answers} : {}),
      ...(historicalThreadGUIDs.current.has(item.guid) ? {historical: true} : {}),
      retracted: item.retracted,
    }));
    callback({scope: attentionScope, replies});
    historicalThreadGUIDs.current.clear();
  }, [attentionScope, attentionAvailable, attentionThreadItems, attentionThreadVerified, lanes, threadStale]);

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
      const response = await chat<unknown>({ op: "thread", lane: THREAD_LANE, before: cursor, limit: 100 });
      applyThread(response, "before");
    } catch {
      setThreadStale(true);
      attentionRepliesCallback.current?.({scope: attentionScope, stale: true});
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
      setAttentionThreadVerified(false);
      historicalThreadGUIDs.current.clear();
    }
    revisionRef.current = revision;
  }, [selectedLane, revision]);

  const refreshLanes = useCallback(async () => {
    const read = ++laneRead.current;
    try {
      const result = await chat<{ lanes: Lane[] }>({ op: "lanes" });
      if (read !== laneRead.current) return;
      if (!Array.isArray(result.lanes)) throw new Error("Invalid destinations");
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
    attentionContextCallback.current?.({
      scope: attentionScope,
      available: attentionAvailable,
      routes: attentionRoutes,
    });
  }, [attentionScope, attentionAvailable, attentionRoutes]);

  useEffect(() => {
    if (!attentionRoute || loadingLanes || !relayReachable) return;
    const destination = lanes.find((item) => item.revision === attentionRoute);
    if (!destination || !attentionRoutes.includes(attentionRoute)) return;
    setSelectedLane(destination.id);
    setSavedSelected(false);
    attentionRouteConsumed.current?.();
  }, [attentionRoute, attentionAvailable, attentionRoutes, lanes, loadingLanes, relayReachable]);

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
        attentionRepliesCallback.current?.({scope: attentionScope, replies: [{
          route: attentionRouteFor(destination),
          ...(result.reply_id || turn.replyId ? {guid: result.reply_id ?? turn.replyId} : {}),
          turn: id,
        }], suppressAlerts: laneId === THREAD_LANE && !attentionThreadVerified});
      }
    },
    [updateTurn, lanes, attentionScope, attentionThreadVerified],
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
    if (!lane || !canCompose) return;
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
    if (!active || !attentionAvailable || !attentionScope || document.visibilityState !== "visible" ||
        typeof IntersectionObserver === "undefined") return;
    const scrollRoot = scrollRef.current?.getNode() ?? null;
    const observer = new IntersectionObserver((entries) => {
      if (!attentionActiveRef.current || document.visibilityState !== "visible") return;
      const replies: AttentionReply[] = [];
      for (const entry of entries) {
        if (!entry.isIntersecting || entry.intersectionRatio < 0.5 || !entry.target.isConnected) continue;
        const node = entry.target as HTMLElement;
        const rect = node.getBoundingClientRect();
        const bounds = scrollRoot?.getBoundingClientRect() ?? {
          left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight,
        };
        const width = Math.max(0, Math.min(rect.right, bounds.right) - Math.max(rect.left, bounds.left));
        const height = Math.max(0, Math.min(rect.bottom, bounds.bottom) - Math.max(rect.top, bounds.top));
        if (!rect.width || !rect.height || width * height / (rect.width * rect.height) < 0.5) continue;
        const route = node.dataset.attentionRoute;
        const turn = node.dataset.attentionTurn;
        if (!route || !turn || !attentionRoutes.includes(route) || attentionReadReceipts.current.has(route + ":" + turn)) continue;
        attentionReadReceipts.current.add(route + ":" + turn);
        replies.push({route, turn, ...(node.dataset.attentionGuid ? {guid: node.dataset.attentionGuid} : {}), read: true});
      }
      if (replies.length) attentionRepliesCallback.current?.({scope: attentionScope, replies});
    }, {root: scrollRoot, threshold: [0.5]});
    document.querySelectorAll<HTMLElement>('[data-attention-receipt="true"]').forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [active, attentionAvailable, attentionRoutes, attentionScope, laneTurns.length, selectedLane]);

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
          <Text className="chat-secure">
            <span className="chat-secure__dot" /> Private workspace
          </Text>
          <Pressable
            className="chat-icon-button"
            accessibilityLabel="Refresh destinations"
            onPress={() => void refreshLanes()}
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
              {threadMode && (
                <ThreadMessages
                  key={revision ?? "legacy"}
                  items={threadItems}
                  retractedGUIDs={thread.retractedGUIDs}
                  lane={THREAD_LANE}
                  laneName={lane?.name ?? "Instinct"}
                  attentionRoute={validLaneRevision(revision) ? revision : undefined}
                  attentionScope={attentionScope}
                  attentionActive={active && document.visibilityState === "visible" &&
                    selectedLane === THREAD_LANE && !savedOpen && !threadStale && attentionThreadVerified}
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
                    <div data-attention-receipt="true" data-attention-route={validLaneRevision(lane?.revision) ? lane.revision : undefined}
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
