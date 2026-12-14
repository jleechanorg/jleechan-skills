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
import {
  ChatMedia,
  ChatTurn,
  LaneDraft,
  loadComposer,
  loadTurns,
  mergeTurn,
  saveComposer,
  saveTurns,
} from "./chatState";
import "./chat.css";

type Lane = {
  revision?: string;
  id: string;
  name: string;
  kind: string;
  online: boolean;
  attachments?: boolean;
};
type TurnResponse = {
  id: string;
  lane?: string;
  text: string;
  reply?: string | null;
  state: "pending" | "replied" | "uncertain";
  media?: ChatMedia[];
};
type AttachmentInput = { kind: string; name: string; data: string };
type DeliveryError = Error & { notSent?: boolean };
type Upload = { file: File; preview?: string };
type FilePreview = { mime: string; size: number; text: string | null; truncated: boolean };

const ATTACHMENT_LIMIT = 32 * 1024 * 1024;
const TEXT_PREVIEW_LIMIT = 12_000;
const POLL_MIN = 500;
const POLL_MAX = 30000;
const POLL_ERROR_MIN = 2000;

type Children = {
  children?: React.ReactNode;
  className?: string;
  accessibilityLabel?: string;
};
type PressableProps = Children & {
  onPress?: () => void;
  disabled?: boolean;
  accessibilityLabel?: string;
  accessibilityRole?: string;
  accessibilityState?: { selected?: boolean };
};

function View({ children, className, accessibilityLabel }: Children) {
  return (
    <div className={className} aria-label={accessibilityLabel}>
      {children}
    </div>
  );
}

function Text({
  children,
  className,
  numberOfLines,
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
    <span className={className} style={style}>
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

export default function Chat({ icon, onStartTask }: { icon: string; onStartTask?: () => void }) {
  const [lanes, setLanes] = useState<Lane[]>([]);
  const [selectedLane, setSelectedLane] = useState("instinct");
  const [turns, setTurns] = useState<Record<string, ChatTurn[]>>(() =>
    loadTurns(),
  );
  const [drafts, setDrafts] = useState<Record<string, LaneDraft>>(
    () => loadComposer().drafts,
  );
  const [quotes, setQuotes] = useState<
    Record<string, { id: string; text: string } | null>
  >(() => loadComposer().quotes);
  const [uploads, setUploads] = useState<Record<string, Upload | null>>({});
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [filePreviews, setFilePreviews] = useState<Record<string, FilePreview>>({});
  const [mediaErrors, setMediaErrors] = useState<Record<string, boolean>>({});
  const [loadingLanes, setLoadingLanes] = useState(true);
  const [laneError, setLaneError] = useState("");
  const [sendError, setSendError] = useState("");
  const [attachmentNotice, setAttachmentNotice] = useState("");

  const turnsRef = useRef(turns);
  const mediaUrlsRef = useRef(mediaUrls);
  const filePreviewsRef = useRef(filePreviews);
  const mediaInflightRef = useRef(new Set<string>());
  const objectUrlsRef = useRef(new Set<string>());
  const scrollRef = useRef<ScrollHandle>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const lane = lanes.find((item) => item.id === selectedLane);
  const laneTurns = turns[selectedLane] ?? [];
  const lastReply = laneTurns.at(-1)?.reply;
  useEffect(() => {
    scrollRef.current?.scrollToEnd({ animated: false });
  }, [selectedLane, lastReply, laneTurns.length]);
  const text = drafts[selectedLane]?.text ?? "";
  const quote = quotes[selectedLane] ?? null;
  const upload = uploads[selectedLane] ?? null;
  const messageText = quote
    ? "Replying to “" +
      quote.text +
      "”" +
      (text.trim() ? "\n\n" + text.trim() : "")
    : text.trim();
  const canCompose = Boolean(text.trim() || upload);
  const queuedFiles = useRef(new Map<string, File>());
  const dispatching = useRef(new Set<string>());
  const pollState = useRef(new Map<string, number>());
  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);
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
    saveComposer({ drafts, quotes });
  }, [drafts, quotes]);

  const refreshLanes = useCallback(async () => {
    try {
      const result = await chat<{ lanes: Lane[] }>({ op: "lanes" });
      setLanes(Array.isArray(result.lanes) ? result.lanes : []);
      setLaneError("");
    } catch {
      setLaneError(
        "Destinations are unavailable. Drafts stay on this computer.",
      );
    } finally {
      setLoadingLanes(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const result = await chat<{ lanes: Lane[] }>({ op: "lanes" });
        if (active) {
          setLanes(Array.isArray(result.lanes) ? result.lanes : []);
          setLaneError("");
        }
      } catch {
        if (active)
          setLaneError(
            "Destinations are unavailable. Drafts stay on this computer.",
          );
      } finally {
        if (active) setLoadingLanes(false);
      }
    };
    void load();
    const interval = window.setInterval(() => {
      void refreshLanes();
    }, 15000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [refreshLanes]);

  const updateTurn = useCallback(
    (laneId: string, id: string, change: Partial<ChatTurn>) => {
      setTurns((current) => {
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
    [],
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
            updateTurn(lane, id, result);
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
  }, [updateTurn]);

  useEffect(() => {
    let cancelled = false;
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
              if (cancelled) return;
              if (item.kind === "file") {
                const preview = await inspectTextFile(blob);
                if (cancelled) return;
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
              setMediaUrls((value) => ({ ...value, [key]: url }));
            })
            .catch(() => {
              if (!cancelled)
                setMediaErrors((value) => ({ ...value, [key]: true }));
            })
            .finally(() => {
              mediaInflightRef.current.delete(key);
            });
        }
      }
    }
    return () => {
      cancelled = true;
    };
  }, [turns, mediaErrors, selectedLane]);

  useEffect(() => () => objectUrlsRef.current.forEach(URL.revokeObjectURL), []);

  const setDraft = (value: string) =>
    setDrafts((all) => ({
      ...all,
      [selectedLane]: {
        text: value,
        replyTo: all[selectedLane]?.replyTo ?? null,
      },
    }));

  const selectFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    if (!lane?.attachments) {
      setAttachmentNotice("Attachments are unavailable for this destination.");
      return;
    }
    if (file.size > ATTACHMENT_LIMIT) {
      setAttachmentNotice("Attachments must be 32 MB or smaller.");
      return;
    }
    setAttachmentNotice("");
    const old = uploads[selectedLane]?.preview;
    if (old) URL.revokeObjectURL(old);
    setUploads((all) => ({
      ...all,
      [selectedLane]: {
        file,
        preview: file.type.startsWith("image/")
          ? URL.createObjectURL(file)
          : undefined,
      },
    }));
  };

  const clearUpload = () => {
    if (upload?.preview) URL.revokeObjectURL(upload.preview);
    setUploads((all) => ({ ...all, [selectedLane]: null }));
  };

  const cancelQueued = (turn: ChatTurn) => {
    if (dispatching.current.has(turn.id)) return;
    queuedFiles.current.delete(turn.id);
    setTurns((current) => ({
      ...current,
      [turn.lane]: current[turn.lane].filter((t) => t.id !== turn.id),
    }));
  };
  const dispatch = async (turn: ChatTurn) => {
    const { id, lane: laneId, text } = turn;
    if (dispatching.current.has(id)) return;
    const file = queuedFiles.current.get(id);
    if (turn.attachmentName && !file) {
      updateTurn(laneId, id, {
        state: "not_sent",
        error: "Reattach the file before sending.",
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
    try {
      const attachment = file
        ? {
            kind: attachmentKind(file),
            name: file.name,
            data: await fileAsBase64(file),
          }
        : undefined;
      submitted = true;
      const result = await chat<TurnResponse>({
        op: "send",
        revision: turn.revision,
        lane: laneId,
        id,
        text,
        attachment,
      });
      if (
        result.id !== id ||
        result.text !== text ||
        (result.lane && result.lane !== laneId)
      )
        throw Error("Receipt mismatch");
      updateTurn(laneId, id, result);
    } catch (error) {
      const failure = error as DeliveryError & { status?: number };
      const known =
        !submitted ||
        failure.notSent ||
        failure.status === 422 ||
        failure.status === 400;
      updateTurn(laneId, id, {
        state: known ? "not_sent" : "uncertain",
        error: failure.message,
      });
    } finally {
      queuedFiles.current.delete(id);
      dispatching.current.delete(id);
    }
  };
  const send = async () => {
    if (!lane || !canCompose) return;
    if (upload && !lane.attachments) {
      setAttachmentNotice("Attachments are unavailable for this destination.");
      return;
    }
    const turn: ChatTurn = {
      id: newId(),
      lane: lane.id,
      text: messageText,
      state: "queued",
      revision: lane.revision,
      createdAt: Date.now(),
      attachmentName: upload?.file.name,
    };
    if (upload) queuedFiles.current.set(turn.id, upload.file);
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
    if (upload?.preview) URL.revokeObjectURL(upload.preview);
    setDrafts((all) => ({
      ...all,
      [selectedLane]: { text: "", replyTo: null },
    }));
    setQuotes((all) => ({ ...all, [selectedLane]: null }));
    setUploads((all) => ({ ...all, [selectedLane]: null }));
    setSendError("");
  };

  const quoteReply = (turn: ChatTurn) => {
    if (!turn.reply) return;
    setQuotes((all) => ({
      ...all,
      [selectedLane]: { id: turn.id, text: turn.reply!.trim().slice(0, 700) },
    }));
    window.setTimeout(
      () =>
        document
          .querySelector<HTMLTextAreaElement>(".chat-composer__input")
          ?.focus(),
      0,
    );
  };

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
          {onStartTask && (
            <button className="primary" onClick={onStartTask}>Start tracked task</button>
          )}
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
      <View className="chat-thread">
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
          {laneTurns.length === 0 ? (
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
              {laneTurns.map((turn) => (
                <View key={turn.lane + ":" + turn.id} className="chat-exchange">
                  <View className="chat-message chat-message--outgoing">
                    <Text className="chat-message__text">{turn.text}</Text>
                    {turn.attachmentName && (
                      <View className="chat-message__attachment">
                        <Paperclip size={15} />
                        <Text>{turn.attachmentName}</Text>
                      </View>
                    )}
                    <View className="chat-message__meta">
                      <Text>{formatTime(turn.createdAt)}</Text>
                      <Text className={"chat-state chat-state--" + turn.state}>
                        {turn.state === "queued"
                          ? "Queued"
                          : turn.state === "replied"
                            ? "Sent"
                            : turn.state === "pending"
                              ? "Sent · awaiting reply"
                              : turn.state === "sending"
                                ? "Sending"
                                : turn.state === "not_sent"
                                  ? "Not sent"
                                  : "Checking delivery"}
                      </Text>
                    </View>
                  </View>
                  {turn.state === "replied" && turn.reply && (
                    <View className="chat-message chat-message--incoming">
                      <View className="chat-message__sender">
                        <View className="chat-avatar">
                          {(lane?.name ?? "M").slice(0, 1).toUpperCase()}
                        </View>
                        <Text>{lane?.name ?? "Reply"}</Text>
                      </View>
                      <Text className="chat-message__text">{turn.reply}</Text>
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
                            {url && item.kind === "image" && (
                              <img
                                src={url}
                                className="chat-media__image"
                                alt={
                                  item.label
                                    ? item.label + " image"
                                    : "Shared image"
                                }
                              />
                            )}
                            {url && item.kind === "video" && (
                              <video
                                src={url}
                                className="chat-media__video"
                                controls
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
                                  <Text className="chat-media__error">
                                    File contents unavailable
                                  </Text>
                                )}
                              </div>
                            )}
                            {item.kind !== "file" && !url && mediaErrors[key] && (
                              <Text className="chat-media__error">
                                Attachment unavailable
                              </Text>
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
                        <Text className="chat-message__meta-text">
                          {formatTime(turn.createdAt)}
                        </Text>
                        <Pressable
                          className="chat-reply"
                          onPress={() => quoteReply(turn)}
                        >
                          <Reply size={14} />
                          <Text>Reply</Text>
                        </Pressable>
                      </View>
                    </View>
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
              accessibilityLabel="Remove reply quote"
              className="chat-quote__close"
              onPress={() =>
                setQuotes((all) => ({ ...all, [selectedLane]: null }))
              }
            >
              <X size={15} />
            </Pressable>
          </View>
        )}
        {upload && (
          <View className="chat-upload">
            {upload.preview ? (
              <img
                src={upload.preview}
                className="chat-upload__image"
                alt="Attachment preview"
              />
            ) : (
              <Paperclip size={16} />
            )}
            <View className="chat-upload__details">
              <Text className="chat-upload__name">{upload.file.name}</Text>
              <Text className="chat-upload__size">
                {Math.max(1, Math.ceil(upload.file.size / 1024))} KB
              </Text>
            </View>
            <Pressable
              className="chat-upload__remove"
              accessibilityLabel="Remove attachment"
              onPress={clearUpload}
            >
              <X size={16} />
            </Pressable>
          </View>
        )}
        {attachmentNotice && (
          <Text className="chat-composer__notice">{attachmentNotice}</Text>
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
            disabled={!lane || Boolean(upload)}
          >
            <FilePlus2 size={19} />
          </Pressable>
          <input
            ref={fileRef}
            className="chat-file-input"
            type="file"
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
              (canCompose && lane ? "chat-composer__send--ready" : "")
            }
            accessibilityLabel="Send message"
            disabled={!canCompose || !lane}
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
      </View>
    </View>
  );
}
